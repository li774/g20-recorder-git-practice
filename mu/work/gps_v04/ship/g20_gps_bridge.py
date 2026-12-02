#!/usr/bin/env python3
"""Read-only NavSatFix and optional RTK subscribers.
Requires the boat's existing ROS 2 Foxy Python environment; installs nothing.
Only /gps GET is served on the explicitly selected n2n address.
"""
import argparse,ipaddress,json,math,threading,time,uuid
from http.server import BaseHTTPRequestHandler,HTTPServer

def clean(value):
 try:
  v=float(value);return v if math.isfinite(v) else None
 except (TypeError,ValueError):return None

class LatestFix:
 def __init__(self):
  self.lock=threading.Lock();self.session=uuid.uuid4().hex;self.seq=0;self.msg=None;self.received=None;self.stamp=None;self.stamp_changed=None
  self.rtk=None;self.rtk_seq=0;self.rtk_received=None;self.rtk_stamp=None;self.rtk_stamp_received=None
 def update(self,msg,now=None):
  now=time.monotonic() if now is None else now;stamp=(msg.header.stamp.sec,msg.header.stamp.nanosec)
  with self.lock:
   self.seq+=1;self.msg=msg;self.received=now
   if stamp!=self.stamp:self.stamp=stamp;self.stamp_changed=now
 def update_rtk(self,msg,now=None):
  now=time.monotonic() if now is None else now
  second=clean(msg.second)
  stamp=(msg.year,msg.month,msg.day,msg.hour,msg.minute,second)
  has_stamp=msg.year>0 and 1<=msg.month<=12 and 1<=msg.day<=31 and 0<=msg.hour<=23 and 0<=msg.minute<=59 and second is not None and 0<=second<61
  with self.lock:
   if has_stamp and (self.rtk_stamp is None or stamp>self.rtk_stamp):
    self.rtk_stamp=stamp;self.rtk_stamp_received=now
   self.rtk_seq+=1;self.rtk_received=now
   self.rtk={'seq':self.rtk_seq,'fix_status':int(msg.fix_status),
             'latitude':clean(msg.lat),'longitude':clean(msg.lon),'diff_age_s':clean(msg.diff_age),
             'stamp_backwards':bool(has_stamp and stamp<self.rtk_stamp)}
 def packet(self,now=None):
  now=time.monotonic() if now is None else now
  with self.lock:
   m=self.msg;fix=None
   if m is not None:
    fix={'latitude':clean(m.latitude),'longitude':clean(m.longitude),'altitude':clean(m.altitude),
         'status':int(m.status.status),'service':int(m.status.service),'stamp_sec':int(m.header.stamp.sec),
         'stamp_nanosec':int(m.header.stamp.nanosec),'frame_id':m.header.frame_id,
         'position_covariance':[clean(v) for v in m.position_covariance],
         'position_covariance_type':int(m.position_covariance_type)}
   has_stamp=self.stamp is not None and self.stamp!=(0,0)
   rtk=None
   if self.rtk is not None:
    # Repeated callbacks with the same receiver UTC do not renew an old solution.
    oldest=min(self.rtk_received,self.rtk_stamp_received) if self.rtk_stamp_received is not None else self.rtk_received
    rtk={**self.rtk,'source_age_s':max(0,now-oldest)}
   return {'schema':1,'session':self.session,'seq':self.seq,'topic':'/StdPosition','fix':fix,
           'rtk':rtk,
           'source_age_s':None if self.received is None else max(0,now-self.received),
           'stamp_stalled':bool(has_stamp and now-self.stamp_changed>3),
           'stamp_available':has_stamp,'server_wall_time':time.time()}

def handler_type(state,allowed):
 class Handler(BaseHTTPRequestHandler):
  def setup(self):
   super().setup();self.connection.settimeout(2)
  def do_GET(self):
   if self.client_address[0]!=allowed:self.send_error(403);return
   if self.path!='/gps':self.send_error(404);return
   data=json.dumps(state.packet(),ensure_ascii=False,allow_nan=False).encode('utf-8')
   self.send_response(200);self.send_header('Content-Type','application/json; charset=utf-8')
   self.send_header('Content-Length',str(len(data)));self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(data)
  def log_message(self,*args):pass
 return Handler

def main():
 parser=argparse.ArgumentParser(description=__doc__)
 parser.add_argument('--bind',default='192.168.100.2');parser.add_argument('--port',type=int,default=8767)
 parser.add_argument('--allow-ip',required=True,help='PC n2n IPv4, e.g. 192.168.100.102')
 args=parser.parse_args()
 network=ipaddress.ip_network('192.168.100.0/24')
 if ipaddress.ip_address(args.bind) not in network or ipaddress.ip_address(args.allow_ip) not in network:parser.error('bind and allow-ip must be on n2n 192.168.100.0/24')
 if not 1024<=args.port<=65535:parser.error('port must be 1024..65535')
 import rclpy
 from rclpy.node import Node
 from rclpy.qos import QoSProfile,QoSReliabilityPolicy,QoSDurabilityPolicy,QoSHistoryPolicy
 from sensor_msgs.msg import NavSatFix
 state=LatestFix();server=HTTPServer((args.bind,args.port),handler_type(state,args.allow_ip));server.timeout=.5
 rclpy.init(args=[])
 node=Node('g20_gps_readonly_'+state.session[:8],enable_rosout=False,start_parameter_services=False,use_global_arguments=False)
 qos=QoSProfile(depth=1,reliability=QoSReliabilityPolicy.BEST_EFFORT,durability=QoSDurabilityPolicy.VOLATILE,history=QoSHistoryPolicy.KEEP_LAST)
 sub=node.create_subscription(NavSatFix,'/StdPosition',state.update,qos)
 try:
  from interfaces.msg import RtkGnssDetails
  node.create_subscription(RtkGnssDetails,'/rtk_gnss_details',state.update_rtk,qos)
  print('READ-ONLY /rtk_gnss_details enabled',flush=True)
 except (ImportError, RuntimeError, AttributeError) as e:
  print('RTK subscription unavailable; /StdPosition remains active: '+str(e),flush=True)
 thread=threading.Thread(target=lambda:rclpy.spin(node),daemon=True);thread.start()
 print('READ-ONLY /StdPosition -> http://%s:%d/gps ; allowed PC %s ; Ctrl+C to stop'%(args.bind,args.port,args.allow_ip),flush=True)
 try:
  server.serve_forever(poll_interval=.5)
 except KeyboardInterrupt:pass
 finally:
  server.server_close();node.destroy_node();rclpy.shutdown();thread.join(timeout=2)

if __name__=='__main__':main()
