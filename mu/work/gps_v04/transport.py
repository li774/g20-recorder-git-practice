"""Read-only USB transport. Does not install anything on the controller."""
import json
import socket
import subprocess
import threading
import time
from collections import deque
from pathlib import Path
from core import JsonStream,snapshot,missing_snapshot,parse_scan
from native_driver import start_native

READ_COMMANDS=frozenset({'CMD_SOCKET_GET_1V1INFO','CMD_SOCKET_GET_STATUS',
                         'CMD_SOCKET_RC_GET_CHANINFO','CMD_SOCKET_GET_PAIR_STATUS'})
CREATE_NO_WINDOW=getattr(subprocess,'CREATE_NO_WINDOW',0)

class Protocol:
    def __init__(self,sock):self.sock=sock;self.decoder=JsonStream()
    def request(self,cmd):
        if cmd not in READ_COMMANDS:raise ValueError('仅允许已验证的只读 GET 指令')
        self.sock.sendall((json.dumps({'cmd':cmd},separators=(',',':'))+'\r\n').encode())
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            self.sock.settimeout(max(.05,deadline-time.monotonic()))
            data=self.sock.recv(65536)
            if not data:raise ConnectionError('遥控器关闭了数据连接')
            for doc in self.decoder.feed(data):
                if doc.get('cmd')==cmd:
                    args=doc.get('args',[])
                    if not isinstance(args,list) or not args or str(args[0])!='1':
                        raise ValueError(f'{cmd} 查询失败: {args}')
                    return doc
        raise TimeoutError('遥控器数据响应超时')

class UsbSource:
    def __init__(self,adb,serial=None):
        self.adb=str(adb);self.serial=serial;self.port=None;self.sock=None;self.protocol=None
        self.scores=deque(maxlen=5)
    def run_adb(self,*args,select=True):
        cmd=[self.adb]+(['-s',self.serial] if self.serial and select else [])+list(args)
        try:
            p=subprocess.run(cmd,capture_output=True,text=True,encoding='utf-8',errors='replace',
                             timeout=8,creationflags=CREATE_NO_WINDOW)
        except FileNotFoundError as e:raise RuntimeError('找不到 adb.exe，请在界面选择 scrcpy 文件夹中的 adb.exe') from e
        if p.returncode:raise RuntimeError((p.stderr or p.stdout).strip()[:600])
        return p.stdout.strip()
    def connect(self):
        # -d explicitly selects a USB transport, excluding wireless ADB endpoints.
        usb_serial=self.run_adb('-d','get-serialno',select=False)
        if not usb_serial or usb_serial=='unknown':raise RuntimeError('未找到 USB 遥控器，请检查线缆及调试授权')
        if self.serial and self.serial!=usb_serial:raise RuntimeError('指定序列号不是当前 USB 设备')
        self.serial=usb_serial
        self.protocol=start_native(self)
    def poll(self,elapsed,*,scan_due=True,on_preview=None):
        raw_responses={};scan_error=''
        for cmd in ('CMD_SOCKET_GET_STATUS','CMD_SOCKET_GET_1V1INFO'):
            raw_responses[cmd]=self.protocol.request(cmd)
        status=[int(v) for v in raw_responses['CMD_SOCKET_GET_STATUS']['args'][1].split(',')]
        raw=raw_responses['CMD_SOCKET_GET_1V1INFO']['args'][1]
        if isinstance(raw,str):raw=json.loads(raw)
        if not isinstance(raw,dict):raise ValueError('信号响应格式错误')
        # Stamp measurements when quality returns, not after an optional slow scan.
        s=snapshot(raw,status,None,elapsed,raw_responses)
        s['acquired_monotonic']=time.monotonic()
        if s['link_valid'] and s['signal_score'] is not None:
            self.scores.append(s['signal_score']);s['signal_score']=sum(self.scores)//len(self.scores)
        else:self.scores.clear()
        s['device_serial']=self.serial
        s['source_driver']='vendor-native-stdio-dual-scan'
        s['scan_attempted'] = scan_due
        s['dev_scan'] = None
        if not scan_due:
            return s
        if on_preview:
            on_preview(s.copy())
        scan=None
        try:
            cmd='CMD_SOCKET_RC_GET_CHANINFO';raw_responses[cmd]=self.protocol.request(cmd)
            scan=parse_scan(raw_responses[cmd]['args'])
        except Exception as e:
            scan_error='信道扫描失败：'+str(e)
            raw_responses['scan_error']=scan_error
            # Timeout/EOF can leave a late frame outstanding; discard that connection.
            if isinstance(e,(OSError,TimeoutError,ConnectionError)):
                self.close()
                # Conservative: do not write pre-failure measurements as a new healthy row.
                raise ConnectionError(scan_error+'；数据源已中断，本条测量无效') from e
        s['scan']=scan
        if s['link_valid']:
            try:
                cmd = 'CMD_SOCKET_SKY_GET_CHANINFO'
                raw_responses[cmd] = self.protocol.request(cmd)
                s['dev_scan'] = parse_scan(raw_responses[cmd]['args'])
            except Exception as e:
                ship_error = '船端信道扫描失败：' + str(e)
                raw_responses['dev_scan_error'] = ship_error
                scan_error = '；'.join(filter(None, (scan_error, ship_error)))
                # Keep this sample's completed status and ground scan, but reconnect
                # before the next query if the bridge transport was interrupted.
                if isinstance(e, OSError):
                    self.close()
        s['scan_auto_mode']=scan.get('auto_mode') if scan else None
        s['error']=scan_error
        return s
    def close(self):
        if self.protocol and hasattr(self.protocol,'close'):
            try:self.protocol.close()
            except Exception:pass
        if self.sock:
            try:self.sock.close()
            except OSError:pass
        self.sock=None;self.protocol=None;self.scores.clear()
        if self.port is not None:
            try:self.run_adb('forward','--remove',f'tcp:{self.port}')
            except Exception:pass
        self.port=None

class Collector(threading.Thread):
    def __init__(self,adb,serial,interval,on_sample,on_preview=None):
        super().__init__(daemon=True);self.source=UsbSource(adb,serial or None)
        self.interval=interval;self.on_sample=on_sample;self.on_preview=on_preview;self.stop_event=threading.Event()
        self.started_at=time.monotonic()
    def stop(self):self.stop_event.set()
    def run(self):
        next_scan = 0
        try:
            while not self.stop_event.is_set():
                start=time.monotonic()
                try:
                    if self.source.protocol is None:
                        self.source.connect()
                        next_scan = 0
                    now = time.monotonic()
                    scan_due = now >= next_scan
                    if scan_due:
                        next_scan = now + 2
                    sample=self.source.poll(now-self.started_at,scan_due=scan_due,on_preview=self.on_preview)
                except Exception as e:
                    sample=missing_snapshot(str(e),time.monotonic()-self.started_at)
                    self.source.close()
                if not self.stop_event.is_set():self.on_sample(sample)
                self.stop_event.wait(max(.05,self.interval-(time.monotonic()-start)))
        finally:self.source.close()
