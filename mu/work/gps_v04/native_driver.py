"""Controller-native read-only client, lifetime owned by PC USB connection."""
import json,queue,threading,time,subprocess,shlex,sys
from pathlib import Path
ALLOWED=frozenset({'CMD_SOCKET_GET_STATUS','CMD_SOCKET_GET_1V1INFO','CMD_SOCKET_RC_GET_CHANINFO',
                   'CMD_SOCKET_SKY_GET_CHANINFO'})
class NativeProtocol:
    def __init__(self,process):
        self.process=process;self.messages=queue.Queue(maxsize=128);self.seq=0
        self.reader=threading.Thread(target=self._read,daemon=True);self.reader.start()
    def _read(self):
        try:
            for line in self.process.stdout:
                if len(line)>1024*1024:raise ValueError('原生响应过大')
                try:doc=json.loads(line)
                except ValueError:continue
                self.messages.put(doc,timeout=1)
        except Exception as e:
            try:self.messages.put({'fatal':str(e)},timeout=1)
            except queue.Full:pass
        finally:
            try:self.messages.put({'eof':True},timeout=1)
            except queue.Full:pass
    def receive(self,deadline):
        try:doc=self.messages.get(timeout=max(.01,deadline-time.monotonic()))
        except queue.Empty:raise TimeoutError('独立采集进程未响应；本条数据无效')
        if doc.get('fatal'):raise ConnectionError('原生采集失败：'+str(doc['fatal']))
        if doc.get('eof'):raise ConnectionError('独立采集进程已结束')
        return doc
    def await_ready(self):
        deadline=time.monotonic()+10
        while time.monotonic()<deadline:
            if self.receive(deadline).get('ready'):return
        raise TimeoutError('独立采集进程启动超时')
    def request(self,cmd):
        if cmd not in ALLOWED:raise ValueError('仅允许独立采集 GET 白名单')
        self.seq+=1;seq=self.seq
        self.process.stdin.write(json.dumps({'cmd':cmd,'id':seq})+'\n');self.process.stdin.flush()
        timeout = 1 if cmd.endswith('_GET_CHANINFO') else 6
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            doc=self.receive(deadline)
            if doc.get('cmd')!=cmd or doc.get('id')!=seq:continue
            args=doc.get('args',[])
            if not args or str(args[0])!='1':raise ValueError(doc.get('error','原生查询失败'))
            return doc
        raise TimeoutError('独立采集响应超时')
    def close(self):
        try:self.process.stdin.close()
        except Exception:pass
        try:self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            try:self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:self.process.kill();self.process.wait(timeout=2)
        for h in (self.process.stdout,):
            try:h.close()
            except Exception:pass

def device_tool_apk(package_paths):
    prefix = 'package:'
    paths = [line[len(prefix):] for line in package_paths.splitlines()
             if line.startswith(prefix + '/') and line.endswith('.apk')]
    base_paths = [path for path in paths if path.endswith('/base.apk')]
    candidates = base_paths or paths
    if len(candidates) != 1:
        raise RuntimeError('无法定位厂商设备助手 APK；请检查设备助手是否已安装')
    return candidates[0]


def start_native(source):
    base=Path(sys.executable).parent if getattr(sys,'frozen',False) else Path(__file__).resolve().parent
    jar=base/'bridge'/'g20bridge.jar'
    if not jar.exists():raise RuntimeError('缺少 bridge/g20bridge.jar，请保留完整工具文件夹')
    package=source.run_adb('shell','pm','path','com.skydroid.devicetool')
    apk = device_tool_apk(package)
    extracted_libs = apk.rsplit('/', 1)[0] + '/lib/arm64'
    lib = extracted_libs + ':' + apk + '!/lib/arm64-v8a'
    remote = '/data/local/tmp/g20-recorder-rf-raw.jar'
    source.run_adb('push',str(jar),remote)
    command='CLASSPATH='+shlex.quote(remote)+' LD_LIBRARY_PATH='+shlex.quote(lib)+' app_process / G20Bridge '+shlex.quote(apk)+' '+shlex.quote(lib)
    process=subprocess.Popen([source.adb,'-s',source.serial,'shell','-T',command],stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,encoding='utf-8',errors='replace',bufsize=1,
        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    protocol=NativeProtocol(process)
    try:protocol.await_ready()
    except Exception:protocol.close();raise
    return protocol
