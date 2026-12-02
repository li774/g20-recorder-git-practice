import unittest,sys,math
from pathlib import Path
from types import SimpleNamespace as Obj
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'ship'))
from g20_gps_bridge import LatestFix
def msg(stamp=10):
 return Obj(header=Obj(stamp=Obj(sec=stamp,nanosec=0),frame_id='gps'),status=Obj(status=0,service=1),latitude=31.,longitude=121.,altitude=float('nan'),position_covariance=[0.]*9,position_covariance_type=0)
class Tests(unittest.TestCase):
 def test_rtk_receiver_stamp_repetition_and_regression(self):
  state = LatestFix()
  msg = Obj(year=2026,month=12,day=1,hour=6,minute=21,second=26,
            fix_status=4,lat=31.,lon=121.,diff_age=1.)
  state.update_rtk(msg, now=1)
  state.update_rtk(msg, now=5)
  self.assertEqual(state.packet(now=5)['rtk']['source_age_s'], 4)
  msg.second=25
  state.update_rtk(msg, now=6)
  self.assertTrue(state.packet(now=6)['rtk']['stamp_backwards'])
  msg.second=27
  state.update_rtk(msg, now=7)
  self.assertEqual(state.packet(now=7)['rtk']['source_age_s'], 0)
 def test_no_message_and_nan_altitude(self):
  s=LatestFix();self.assertIsNone(s.packet(1)['fix']);s.update(msg(),1);p=s.packet(1.5)
  self.assertEqual(p['source_age_s'],.5);self.assertIsNone(p['fix']['altitude'])
 def test_callback_receipt_does_not_hide_stalled_sensor_time(self):
  s=LatestFix();s.update(msg(),1);s.update(msg(),5)
  self.assertTrue(s.packet(5.1)['stamp_stalled'])
  s.update(msg(11),5.2);self.assertFalse(s.packet(5.3)['stamp_stalled'])
 def test_monotonic_age_independent_of_wall_clock(self):
  s=LatestFix();s.update(msg(),2);self.assertEqual(s.packet(8)['source_age_s'],6)
if __name__=='__main__':unittest.main()
