"""Pure protocol decoding and durable test-session recording."""
import codecs
import csv
import json
import math
import os
import re
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from gps import GPS_FIELDS

RAW_FIELDS = [f'{p}_{k}' for p in ('ap','dev') for k in
              ('snr','gain_a','gain_b','tx_mcs','tx_power','tx_chan','tx_freq_khz','ldpc_err','ldpc_num')]
BAND_METRICS = (
    ('lfs_low_band_chan_snr', '低频段 SNR'),
    ('lfs_low_band_gain_a', '低频段 A（原值）'),
    ('lfs_low_band_gain_b', '低频段 B（原值）'),
    ('lfs_high_band_chan_snr', '高频段 SNR'),
    ('lfs_high_band_gain_a', '高频段 A（原值）'),
    ('lfs_high_band_gain_b', '高频段 B（原值）'),
)
BAND_FIELDS = [f'{prefix}_{key}' for prefix in ('ap', 'dev') for key, _ in BAND_METRICS]
CONTROLLER_STATE_METRICS = frozenset({'tx_power','tx_chan','tx_freq_khz','frequency_mhz','band'})
FIELDS = ['timestamp','elapsed_s','test_name','antenna','source_ok','radio_connected','link_valid',
          'signal_score','signal_score_method','ap_frequency_mhz','ap_band','dev_frequency_mhz',
          'dev_band','scan_auto_mode','error','source_driver'] + RAW_FIELDS + GPS_FIELDS + BAND_FIELDS + ['signal_score_instant']
GPS_CSV_FIELDS = ['elapsed_s', *GPS_FIELDS]
EVENT_FIELDS = ['timestamp', 'elapsed_s', 'event', 'detail']

CSV_LABELS = {
    'timestamp': '电脑时间', 'elapsed_s': '记录经过时间／秒',
    'test_name': '测试名称', 'antenna': '天线配置',
    'source_ok': '无线采集源正常', 'radio_connected': '无线已连接',
    'link_valid': '链路数据有效', 'signal_score': '连接质量分数',
    'signal_score_instant': '即时质量分数',
    'signal_score_method': '质量分数计算方式', 'scan_auto_mode': '扫描自动模式原值',
    'error': '采集错误', 'source_driver': '无线采集驱动',
    'gps_source_ok': '定位数据源可读', 'gps_valid': '定位有效',
    'gps_reason': '定位状态说明', 'gps_received_at': '电脑收到定位的时间',
    'gps_age_s': '定位数据年龄／秒', 'gps_session': '船端定位桥接会话标识',
    'gps_seq': '定位消息序号', 'gps_latitude': '船端纬度／度',
    'gps_longitude': '船端经度／度', 'gps_altitude': '船端定位高度／米',
    'gps_fix_status': '定位状态码', 'gps_service': '卫星系统标志位',
    'gps_stamp_sec': '船端定位时间戳秒部分',
    'gps_stamp_nanosec': '船端定位时间戳纳秒部分',
    'shore_latitude': '岸点纬度／度', 'shore_longitude': '岸点经度／度',
    'distance_m': '距岸点水平直线距离／米',
    'distance_source': '测距船位来源', 'rtk_fix_status': '船控RTK定位解状态码',
    'rtk_age_s': 'RTK消息距今估算／秒', 'rtk_diff_age_s': '差分龄期／秒',
    'rtk_latitude': '船控RTK纬度／度', 'rtk_longitude': '船控RTK经度／度',
    'event': '事件类型', 'detail': '事件详情',
}
RADIO_LABELS = {
    'snr': '信噪比', 'gain_a': '天线 A 接收强度原值', 'gain_b': '天线 B 接收强度原值',
    'tx_mcs': '发射 MCS 芯片原值', 'tx_power': '发射功率原值', 'tx_chan': '发射信道编号',
    'tx_freq_khz': '发射频率／kHz', 'ldpc_err': 'LDPC 错误块字段原值',
    'ldpc_num': 'LDPC 错误帧字段原值', 'frequency_mhz': '发射频率／MHz', 'band': '工作频段',
    **dict(BAND_METRICS),
}
CSV_LABELS.update({
    f'{prefix}_{key}': end + label
    for prefix, end in (('ap', '岸端'), ('dev', '船端'))
    for key, label in RADIO_LABELS.items()
})


def csv_headers(fields):
    return [f'{field}（{CSV_LABELS[field]}）' for field in fields]


def read_recording_csv(stream):
    reader = csv.DictReader(stream)
    if reader.fieldnames is not None:
        canonical = [name.partition('（')[0] if name.endswith('）') else name
                     for name in reader.fieldnames]
        if len(canonical) != len(set(canonical)):
            raise ValueError('CSV 表头包含重复字段')
        reader.fieldnames = canonical
    return reader

def local_time():
    return datetime.now().astimezone().isoformat(timespec='milliseconds')

def number(value):
    try:
        x=float(value)
        return int(x) if math.isfinite(x) and x.is_integer() else (x if math.isfinite(x) else None)
    except (ValueError,TypeError):
        return None

class JsonStream:
    """JSON documents can span lines; CRLF is whitespace, not a framing rule."""
    def __init__(self):
        self.buffer=''
        self.utf8=codecs.getincrementaldecoder('utf-8')()
    def feed(self,data):
        self.buffer+=self.utf8.decode(data)
        if len(self.buffer)>1024*1024:
            raise ValueError('状态响应超过 1 MB')
        text=self.buffer
        decoder=json.JSONDecoder(); docs=[]
        while text.strip():
            text=text.lstrip()
            try: obj,end=decoder.raw_decode(text)
            except json.JSONDecodeError: break
            if not isinstance(obj,dict): raise ValueError('状态响应不是对象')
            docs.append(obj);text=text[end:]
        self.buffer=text
        return docs

def quality_score(snr):
    """APK SignalQualityKeyCall thresholds; pre-smoothing score, NOT percent."""
    snr=number(snr)
    if snr is None:return None
    if not 0<=snr<=100:snr=0
    limits=[0,2,4,7,9,12,15]
    if snr>=15:return 100
    for i,limit in enumerate(limits):
        if snr<=limit:
            if i==0:return 0
            lo=limits[i-1]
            return int((i-1)*100/7+(snr-lo)/(limit-lo)*100/7)

def parse_scan(args):
    if len(args)<5 or str(args[0])!='1':raise ValueError('信道扫描查询失败')
    count=int(args[1]);freq=[int(x) for x in args[3].split(',') if x]
    power=[int(x) for x in args[4].split(',') if x]
    if count!=len(freq) or count!=len(power) or not 0<count<=256:
        raise ValueError('信道扫描数组长度不一致')
    return {'auto_mode':int(args[2]),'frequencies_khz':freq,'values':power}

def band(freq_mhz):
    if freq_mhz is None:return None
    if 2300<=freq_mhz<2500:return '2.4 GHz'
    if 4900<=freq_mhz<6000:return '5 GHz'
    return '其他'

def scan_current_index(sample, endpoint='ap'):
    scan = sample.get('dev_scan' if endpoint == 'dev' else 'scan') or {}
    channel = number(sample.get(endpoint + '_tx_chan'))
    if channel is None or not 0 <= channel < len(scan.get('frequencies_khz', [])):
        return None
    return int(channel) if channel == int(channel) else None

def snapshot(raw,status,scan,elapsed,raw_responses=None):
    state=status[0] if status else None
    connected=None if state is None else state in (1,2)
    instant = quality_score(raw.get('ap_snr')) if connected else None
    s={'timestamp':local_time(),'elapsed_s':round(elapsed,3),'source_ok':True,
       'radio_connected':connected,'link_valid':connected is True,
       'signal_score':instant,'signal_score_instant':instant,
       'signal_score_method':'岸端 SNR 按 APK 阈值换算；signal_score 取最近 5 点均值',
       'scan':scan,'scan_auto_mode':scan.get('auto_mode') if scan else None,
       'status_raw':status,'raw':raw,'responses':raw_responses or {},'error':''}
    for field in (*RAW_FIELDS, *BAND_FIELDS):
        prefix, _, metric = field.partition('_')
        usable = connected or (prefix == 'ap' and metric in CONTROLLER_STATE_METRICS)
        s[field] = number(raw.get(field)) if usable else None
    for prefix in ('ap','dev'):
        khz=s.get(prefix+'_tx_freq_khz')
        freq=khz/1000 if khz is not None else None
        s[prefix+'_frequency_mhz']=freq;s[prefix+'_band']=band(freq)
    return s

def missing_snapshot(error,elapsed):
    s=snapshot({},None,None,elapsed)
    s.update(source_ok=False,link_valid=False,error=str(error))
    return s

class EventTracker:
    def __init__(self):
        self.last=None
    def update(self,s):
        prev=self.last; self.last=s
        if prev is None:return []
        events=[]
        if prev['source_ok']!=s['source_ok']:
            events.append(('SOURCE_RECOVERED' if s['source_ok'] else 'SOURCE_LOST',s.get('error','')))
        if not(prev['source_ok'] and s['source_ok']):return events
        a,b=prev['radio_connected'],s['radio_connected']
        if a is not None and b is not None and a!=b:
            events.append(('RADIO_CONNECTED' if b else 'RADIO_DISCONNECTED','无线状态变化'))
        # Ground channels still hop while searching; preserve these events with explicit context.
        for prefix,title in [('ap','地面端'),('dev','天空端')]:
            if prefix=='dev' and not(prev['link_valid'] and s['link_valid']):continue
            old,new=prev.get(prefix+'_tx_chan'),s.get(prefix+'_tx_chan')
            of,nf=prev.get(prefix+'_frequency_mhz'),s.get(prefix+'_frequency_mhz')
            if old is not None and new is not None and (old!=new or of!=nf):
                events.append(('CHANNEL_CHANGE',f'{title}: CH {old} / {of} MHz → CH {new} / {nf} MHz；无线连接={b}'))
        return events

def safe_csv(value):
    # Formula prefixes are escaped only for strings. Negative measurements stay numeric.
    if isinstance(value,str) and value.lstrip().startswith(('=','+','-','@','\t','\r')):
        return "'"+value
    return value

class Recorder:
    def __init__(self,root,metadata):
        self.lock=threading.RLock();self.closed=False;self.count=0;self.gps_count=0;self.started_at=time.monotonic();self.last_gps_state=None
        self.metadata={**metadata,'created_at':local_time(),'format_version':2,
                       'distance_gps':'岸点手动确认；优先船控RTK固定解，否则用有效的StdPosition；水平大圆距离；接收时刻关联',
                       'units':'天线/功率保留厂商原值；信道扫描单位待确认；GPS经纬度为度；距离为米',
                       'signal_score':'岸端 SNR 按 APK 阈值换算；即时分与最近 5 点均值分别记录',
                       'validity':'link_valid=false 时链路测量留空；岸端本机发射状态可保留；设备响应保存在 raw.jsonl',
                       'rf_provenance':'MCS 和 LDPC 为芯片查询原值；LDPC 的比例刻度未确认'}
        slug=re.sub(r'[^\w\-\u4e00-\u9fff]','_',str(metadata.get('test_name','测试')))[:48] or '测试'
        self.folder=Path(root)/(datetime.now().strftime('%Y%m%d_%H%M%S_%f')+'_'+slug)
        self.folder.mkdir(parents=True,exist_ok=False)
        (self.folder/'metadata.json').write_text(json.dumps(self.metadata,ensure_ascii=False,indent=2),encoding='utf-8')
        self.handles=[]
        try:
            self.samples=(self.folder/'samples.csv').open('w',encoding='utf-8-sig',newline='');self.handles.append(self.samples)
            self.events=(self.folder/'events.csv').open('w',encoding='utf-8-sig',newline='');self.handles.append(self.events)
            self.raw=(self.folder/'raw.jsonl').open('w',encoding='utf-8');self.handles.append(self.raw)
            self.gps_file=(self.folder/'gps.csv').open('w',encoding='utf-8-sig',newline='');self.handles.append(self.gps_file)
            self.gps_raw=(self.folder/'gps_raw.jsonl').open('w',encoding='utf-8');self.handles.append(self.gps_raw)
            self.gw = csv.writer(self.gps_file)
            self.gw.writerow(csv_headers(GPS_CSV_FIELDS))
            self.sw = csv.writer(self.samples)
            self.sw.writerow(csv_headers(FIELDS))
            self.ew = csv.writer(self.events)
            self.ew.writerow(csv_headers(EVENT_FIELDS))
            self.tracker=EventTracker();self.start_elapsed=None
            self._event('SESSION_START','开始记录',0);self.flush()
        except Exception:
            for h in self.handles:h.close()
            raise
    def _event(self,event,detail,elapsed):
        self.ew.writerow([local_time(),elapsed,event,safe_csv(detail)])
    def elapsed(self):return round(time.monotonic()-self.started_at,3)
    def write(self,s):
        with self.lock:
            if self.closed:raise RuntimeError('记录已关闭')
            if self.start_elapsed is None:self.start_elapsed=s['elapsed_s']
            row={**s,'collector_elapsed_s':s['elapsed_s'],'elapsed_s':self.elapsed(),
                 'test_name':self.metadata.get('test_name',''),'antenna':self.metadata.get('antenna','')}
            self.raw.write(json.dumps(row,ensure_ascii=False,allow_nan=False)+'\n')
            self.sw.writerow([safe_csv(row.get(k)) for k in FIELDS])
            for event,detail in self.tracker.update(s):self._event(event,detail,row['elapsed_s'])
            self.count+=1;self.flush()
    def write_gps(self,g):
        with self.lock:
            if self.closed:raise RuntimeError('记录已关闭')
            row={**g,'elapsed_s':self.elapsed()}
            self.gps_raw.write(json.dumps(row,ensure_ascii=False,allow_nan=False)+'\n')
            self.gw.writerow([safe_csv(row.get(k)) for k in GPS_CSV_FIELDS])
            state=(bool(g.get('gps_source_ok')),bool(g.get('gps_valid')),g.get('gps_session'))
            if state!=self.last_gps_state:
                event='GPS_VALID' if state[1] else ('GPS_INVALID' if state[0] else 'GPS_SOURCE_LOST')
                self._event(event,g.get('gps_reason',''),row['elapsed_s']);self.last_gps_state=state
            self.gps_count+=1;self.flush()
    def annotate(self,text):
        with self.lock:
            if self.closed:raise RuntimeError('记录已关闭')
            self._event('MARK',text,self.elapsed());self.flush()
    def flush(self):
        for h in self.handles:h.flush();os.fsync(h.fileno())
    def close(self):
        with self.lock:
            if self.closed:return
            try:self._event('SESSION_STOP',f'记录结束，共 {self.count} 条',self.elapsed());self.flush()
            finally:
                for h in self.handles:h.close()
                self.closed=True
