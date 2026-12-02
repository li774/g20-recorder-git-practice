import unittest,sys,math
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from gps import GpsStore,haversine_m,decode_packet
def packet(**kw):
 d={'schema':1,'session':'boat-1','seq':1,'topic':'/StdPosition','source_age_s':0.1,'stamp_stalled':False,
    'fix':{'latitude':31.0,'longitude':121.0,'altitude':2,'status':0,'service':1,'stamp_sec':1718630000,'stamp_nanosec':0}}
 d.update(kw);return d
class Tests(unittest.TestCase):
 def test_distance_uses_fresh_rtk_fixed_position_and_falls_back_to_std_position(self):
  store = GpsStore()
  store.set_origin(31, 121)
  fixed = {'fix_status': 4, 'latitude': 31.001, 'longitude': 121.0,
           'source_age_s': .1, 'diff_age_s': 1.0}
  row = store.ingest(packet(rtk=fixed), 10, .1)
  self.assertEqual(row['rtk_fix_status'], 4)
  self.assertEqual(row['distance_source'], 'RTK_FIXED')
  self.assertAlmostEqual(row['distance_m'], 111.195, places=3)
  self.assertEqual(row['gps_latitude'], 31.0)
  row = store.ingest(packet(seq=2, rtk={**fixed, 'fix_status': 5}), 11, .1)
  self.assertEqual(row['rtk_fix_status'], 5)
  self.assertEqual(row['distance_source'], 'STD_POSITION')
  self.assertEqual(row['distance_m'], 0)
  row = store.ingest(packet(seq=3, rtk={**fixed, 'source_age_s': 3}), 12, .1)
  self.assertIsNone(row['rtk_fix_status'])
  self.assertEqual(row['distance_source'], 'STD_POSITION')

 def test_repeated_rtk_payload_cannot_extend_fixed_status(self):
  store = GpsStore()
  fixed = {'fix_status': 4, 'latitude': 31.001, 'longitude': 121.0,
           'source_age_s': .1, 'seq': 1}
  store.ingest(packet(rtk=fixed), 10, .1)
  row = store.ingest(packet(seq=2, rtk=fixed), 14, .1)
  self.assertIsNone(row['rtk_fix_status'])
 def test_distance_zero_and_equator(self):
  self.assertEqual(haversine_m(31,121,31,121),0)
  self.assertAlmostEqual(haversine_m(0,0,0,1),111195,delta=2)
 def test_no_fix_nan_and_out_of_range_rejected(self):
  for changes in ({'status':-1},{'latitude':float('nan')},{'longitude':181}):
   d=packet();d['fix'].update(changes);self.assertFalse(decode_packet(d,0.1)['gps_valid'])
 def test_bridge_age_plus_network_delay_not_boat_clock(self):
  d=decode_packet(packet(source_age_s=4),1.2);self.assertFalse(d['gps_valid'])
  self.assertTrue(decode_packet(packet(),0.1)['gps_valid'])
 def test_timestamp_stall_invalid(self):
  self.assertFalse(decode_packet(packet(stamp_stalled=True),0.1)['gps_valid'])
 def test_associate_only_previous_position_and_expire(self):
  s=GpsStore();s.ingest(packet(),received=10,rtt=.1)
  self.assertFalse(s.fields(at=9)['gps_valid'])
  self.assertTrue(s.fields(at=11)['gps_valid'])
  self.assertFalse(s.fields(at=14)['gps_valid'])
 def test_restart_flushes_old_session(self):
  s=GpsStore();s.ingest(packet(),10,.1);s.ingest(packet(session='boat-2'),11,.1)
  self.assertFalse(s.fields(at=10.5)['gps_valid'])
  self.assertEqual(s.fields(at=11.5)['gps_session'],'boat-2')
 def test_invalid_latest_never_falls_back_to_good(self):
  s=GpsStore();s.ingest(packet(),10,.1)
  d=packet(seq=2);d['fix']['status']=-1;s.ingest(d,11,.1)
  self.assertFalse(s.fields(at=11.2)['gps_valid'])
 def test_out_of_order_sequence_rejected(self):
  s=GpsStore();s.ingest(packet(seq=3),10,.1)
  with self.assertRaises(ValueError):s.ingest(packet(seq=2),11,.1)
 def test_shore_origin_explicit(self):
  s=GpsStore();s.ingest(packet(),10,.1)
  self.assertIsNone(s.fields(at=11)['distance_m'])
  s.set_origin(31,121);self.assertEqual(s.fields(at=11)['distance_m'],0)
 def test_network_error_invalidates_position(self):
  s=GpsStore();s.ingest(packet(),10,.1);s.fail('offline',received=11)
  self.assertFalse(s.fields(at=11.1)['gps_valid'])
 def test_replayed_packet_does_not_refresh_position_age(self):
  s=GpsStore();p=packet();s.ingest(p,10,.1);s.ingest(p,12,.1);s.ingest(p,14,.1)
  self.assertFalse(s.fields(at=14)['gps_valid'])
 def test_backward_source_time_rejected_until_forward(self):
  s=GpsStore();p=packet();s.ingest(p,10,.1)
  q=packet(seq=2);q['fix']['stamp_sec']-=1;s.ingest(q,11,.1)
  self.assertFalse(s.fields(at=11)['gps_valid'])
  q=packet(seq=3);q['fix']['stamp_sec']+=1;s.ingest(q,12,.1)
  self.assertTrue(s.fields(at=12)['gps_valid'])
if __name__=='__main__':unittest.main()
