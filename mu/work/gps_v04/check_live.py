import time,json,threading,csv
from pathlib import Path
from gps import GpsStore,GpsReceiver
from core import Recorder
from transport import UsbSource
store=GpsStore();lock=threading.Lock()
record=Recorder(Path(__file__).parent/'validation',{'test_name':'GPS_USB静态核对','antenna':'未标注','shore_origin':None,'notes':'现场确认静止、推进器禁用；非航行测试；未设岸点',
 'gps_endpoint':'http://192.168.100.2:8767/gps'})
def receive(g):record.write_gps(g)
gps=GpsReceiver('192.168.100.2',8767,store,receive);usb=UsbSource(r'D:\桌面\scrcpy-win64-v3.3.4\adb.exe')
start=time.monotonic();gps.start()
try:
 usb.connect()
 for i in range(12):
  s=usb.poll(time.monotonic()-start);s.update(store.fields(at=s['acquired_monotonic']));record.write(s)
  if i in (0,11):print(json.dumps({k:s.get(k) for k in ['source_ok','radio_connected','gps_source_ok','gps_valid','gps_age_s','distance_m','gps_fix_status']},ensure_ascii=True),flush=True)
  time.sleep(1)
finally:
 gps.stop();gps.join(timeout=4);usb.close();record.close()
with (record.folder/'samples.csv').open(encoding='utf-8-sig') as f:radio=list(csv.DictReader(f))
with (record.folder/'gps.csv').open(encoding='utf-8-sig') as f:positions=list(csv.DictReader(f))
report={'rf_rows':len(radio),'gps_rows':len(positions),'valid_gps_rf_rows':sum(s['gps_valid']=='True' for s in radio),
 'all_rf_source_ok':all(s['source_ok']=='True' for s in radio),'distance_unset':all(s['distance_m']=='' for s in radio),
 'note':'真实静态采集；没有岸端坐标，不声称实测距离已验证'}
print(json.dumps(report,ensure_ascii=True),flush=True)
(Path(__file__).parent/'live_validation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
