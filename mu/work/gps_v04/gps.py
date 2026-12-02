"""Read-only position receiver and conservative RF/GPS time association."""
import collections,datetime,ipaddress,json,math,threading,time,urllib.request
GPS_FIELDS=['gps_source_ok','gps_valid','gps_reason','gps_received_at','gps_age_s','gps_session','gps_seq',
 'gps_latitude','gps_longitude','gps_altitude','gps_fix_status','gps_service','gps_stamp_sec','gps_stamp_nanosec',
 'shore_latitude','shore_longitude','distance_m','distance_source','rtk_fix_status','rtk_age_s',
 'rtk_diff_age_s','rtk_latitude','rtk_longitude']
RTK_FIX_LABELS={0:'未定位',1:'单点定位',4:'固定解',5:'浮点解'}
def finite(v):
 if isinstance(v,bool):return None
 try:
  v=float(v);return v if math.isfinite(v) else None
 except (TypeError,ValueError):return None
def coordinates(lat,lon):
 lat,lon=finite(lat),finite(lon)
 if lat is None or lon is None or not -90<=lat<=90 or not -180<=lon<=180:raise ValueError('经纬度无效：纬度-90～90，经度-180～180')
 return lat,lon
def haversine_m(a,b,c,d):
 a,b=coordinates(a,b);c,d=coordinates(c,d)
 p,q=math.radians(a),math.radians(c);dp=q-p;dl=math.radians(d-b)
 v=math.sin(dp/2)**2+math.cos(p)*math.cos(q)*math.sin(dl/2)**2
 return 6371008.8*2*math.asin(math.sqrt(min(1,max(0,v))))
def east_north(origin,lat,lon):
 distance=haversine_m(*origin,lat,lon);a,b=map(math.radians,origin);c,d=map(math.radians,(lat,lon))
 bearing=math.atan2(math.sin(d-b)*math.cos(c),math.cos(a)*math.sin(c)-math.sin(a)*math.cos(c)*math.cos(d-b))
 return distance*math.sin(bearing),distance*math.cos(bearing)
def decode_packet(p,rtt,max_age=3):
 if not isinstance(p,dict) or type(p.get('schema')) is not int or p['schema']!=1:raise ValueError('定位协议版本不匹配')
 if not isinstance(p.get('session'),str) or not p['session'] or type(p.get('seq')) is not int or p['seq']<0:raise ValueError('定位会话/序号无效')
 if p.get('topic')!='/StdPosition':raise ValueError('非预期定位话题')
 f=p.get('fix') or {};age=finite(p.get('source_age_s'));rtt=finite(rtt)
 age=None if age is None or rtt is None or age<0 or rtt<0 else age+rtt
 status=f.get('status');status=status if type(status) is int else None
 lat,lon=finite(f.get('latitude')),finite(f.get('longitude'));reason='有效'
 try:coordinates(lat,lon)
 except ValueError:reason='经纬度无效'
 if status is None or status<0:reason='尚未有效定位'
 if p.get('stamp_stalled'):reason='定位源时间戳停止更新'
 if age is None or age>max_age:reason='定位数据超时或尚无消息'
 return {'gps_source_ok':True,'gps_valid':reason=='有效','gps_reason':reason,'gps_age_s':age,
  'gps_received_at':datetime.datetime.now().astimezone().isoformat(timespec='milliseconds'),
  'gps_session':p['session'],'gps_seq':p['seq'],'gps_latitude':lat,'gps_longitude':lon,
  'gps_altitude':finite(f.get('altitude')),'gps_fix_status':status,'gps_service':f.get('service'),
  'gps_stamp_sec':f.get('stamp_sec'),'gps_stamp_nanosec':f.get('stamp_nanosec'),'gps_raw':p}
class GpsStore:
 def __init__(self,max_age=3):
  self.max_age=max_age;self.lock=threading.RLock();self.frames=collections.deque(maxlen=120);self.session=None;self.seq=None;self.origin=None
  self.last_packet=None;self.last_received=None;self.last_age=None;self.last_stamp=None;self.stamp_changed=None
  self.rtk_seq=None;self.rtk_received=None;self.rtk_age=None
 def set_origin(self,lat,lon):
  with self.lock:self.origin=coordinates(lat,lon)
 def clear_origin(self):
  with self.lock:self.origin=None
 def ingest(self,p,received=None,rtt=0):
  received=time.monotonic() if received is None else received;frame=decode_packet(p,rtt,self.max_age)
  with self.lock:
   if self.session==p['session'] and self.seq is not None and p['seq']<self.seq:raise ValueError('定位序号倒退')
   if self.session!=p['session']:
    self.frames.clear();self.last_packet=None;self.last_stamp=None;self.stamp_changed=None
    self.rtk_seq=None;self.rtk_received=None;self.rtk_age=None
   if self.last_received is not None and self.session==p['session'] and received<self.last_received:raise ValueError('电脑接收顺序倒退')
   if self.last_packet is not None and self.seq==p['seq']:
    if p.get('fix')!=self.last_packet.get('fix'):raise ValueError('相同定位序号内容变化')
    # A repeated HTTP response cannot rejuvenate the underlying measurement.
    if self.last_age is not None:
     frame['gps_age_s']=max(frame.get('gps_age_s') or 0,self.last_age+received-self.last_received)
    if frame['gps_age_s'] is None or frame['gps_age_s']>self.max_age:frame.update(gps_valid=False,gps_reason='定位数据已超时')
   sec,nsec=frame.get('gps_stamp_sec'),frame.get('gps_stamp_nanosec')
   stamp=(sec,nsec) if type(sec) is int and type(nsec) is int and 0<=nsec<1000000000 and (sec,nsec)!=(0,0) else None
   if stamp is not None:
    if self.last_stamp is not None and stamp<self.last_stamp:frame.update(gps_valid=False,gps_reason='定位源时间戳倒退')
    elif self.last_stamp is None or stamp>self.last_stamp:self.last_stamp=stamp;self.stamp_changed=received
    elif received-self.stamp_changed>self.max_age:frame.update(gps_valid=False,gps_reason='定位源时间戳停止更新')
   rtk=p.get('rtk')
   if isinstance(rtk,dict):
    age,delay=finite(rtk.get('source_age_s')),finite(rtt)
    if age is not None and delay is not None and age>=0 and delay>=0:
     age+=delay
     seq=rtk.get('seq')
     if type(seq) is int and (self.rtk_seq is None or seq>=self.rtk_seq):
      if seq==self.rtk_seq:age=max(age,self.rtk_age+received-self.rtk_received)
      self.rtk_seq,self.rtk_age,self.rtk_received=seq,age,received
     elif type(seq) is int:
      age=None
     frame['rtk_age_s']=age
     status=rtk.get('fix_status')
     if age is not None and age<=self.max_age and not rtk.get('stamp_backwards') and type(status) is int:
      frame['rtk_fix_status']=status
      if status in (4,5):
       correction_age=finite(rtk.get('diff_age_s'))
       if correction_age is not None and correction_age>=0:frame['rtk_diff_age_s']=correction_age
       try:frame['rtk_latitude'],frame['rtk_longitude']=coordinates(rtk.get('latitude'),rtk.get('longitude'))
       except ValueError:pass
   self.last_packet=p;self.last_received=received;self.last_age=frame.get('gps_age_s')
   self.session=p['session'];self.seq=p['seq'];self.frames.append((received,frame))
  return self.fields(at=received)
 def fail(self,error,received=None):
  received=time.monotonic() if received is None else received
  with self.lock:self.frames.append((received,{'gps_source_ok':False,'gps_valid':False,'gps_reason':str(error),
    'gps_received_at':datetime.datetime.now().astimezone().isoformat(timespec='milliseconds')}))
  return self.fields(at=received)
 def fields(self,at=None):
  at=time.monotonic() if at is None else at
  with self.lock:
   row={k:None for k in GPS_FIELDS};row.update(gps_source_ok=False,gps_valid=False,gps_reason='等待定位数据')
   prior=next(((t,f) for t,f in reversed(self.frames) if t<=at),None)
   if prior:
    t,f=prior;row.update(f);age=f.get('gps_age_s')
    if age is not None:
     row['gps_age_s']=round(age+at-t,3)
     if row['gps_age_s']>self.max_age:row.update(gps_valid=False,gps_reason='定位数据已超时')
   if self.origin:
    row['shore_latitude'],row['shore_longitude']=self.origin
   if row['rtk_age_s'] is not None:
    row['rtk_age_s']=round(row['rtk_age_s']+at-t,3)
    if row['rtk_age_s']>self.max_age:
     row.update(rtk_fix_status=None,rtk_diff_age_s=None,rtk_latitude=None,rtk_longitude=None)
   if self.origin:
    if row['rtk_fix_status']==4 and row['rtk_latitude'] is not None:
     row['distance_source']='RTK_FIXED'
     row['distance_m']=round(haversine_m(*self.origin,row['rtk_latitude'],row['rtk_longitude']),3)
    elif row['gps_valid']:
     row['distance_source']='STD_POSITION'
     row['distance_m']=round(haversine_m(*self.origin,row['gps_latitude'],row['gps_longitude']),3)
   if not row['gps_valid']:
    # Do not let raw last-position fields look like current coordinates.
    row.update(gps_latitude=None,gps_longitude=None,gps_altitude=None)
   return row
class NoRedirect(urllib.request.HTTPRedirectHandler):
 def redirect_request(self,*args,**kwargs):raise ValueError('定位接口不接受重定向')
def endpoint(host,port):
 ip=ipaddress.ip_address(host)
 if ip.version!=4 or not (ip in ipaddress.ip_network('192.168.100.0/24') or ip.is_loopback):raise ValueError('定位地址须为n2n的192.168.100.*，或本机离线测试地址')
 port=int(port)
 if not 1<=port<=65535:raise ValueError('端口范围1～65535')
 return 'http://'+str(ip)+':'+str(port)+'/gps'
class GpsReceiver(threading.Thread):
 def __init__(self,host,port,store,on_sample):
  super().__init__(daemon=True);self.url=endpoint(host,port);self.store=store;self.on_sample=on_sample;self.stop_event=threading.Event()
  self.opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
 def stop(self):self.stop_event.set()
 def run(self):
  while not self.stop_event.is_set():
   start=time.monotonic()
   try:
    req=urllib.request.Request(self.url,headers={'Accept':'application/json','Cache-Control':'no-cache'})
    with self.opener.open(req,timeout=2) as response:
     body=response.read(65537)
     if len(body)>65536:raise ValueError('定位响应过大')
     payload=json.loads(body)
    now=time.monotonic();row=self.store.ingest(payload,received=now,rtt=now-start)
   except Exception as e:row=self.store.fail(str(e))
   if not self.stop_event.is_set():self.on_sample(row)
   self.stop_event.wait(max(.05,1-(time.monotonic()-start)))
