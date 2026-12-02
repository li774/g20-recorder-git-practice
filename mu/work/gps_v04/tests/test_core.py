import unittest,sys,json,tempfile,csv
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import core

class Tests(unittest.TestCase):
 def test_recording_csv_headers_include_chinese_and_keep_stable_keys(self):
  with tempfile.TemporaryDirectory() as directory:
   recorder = core.Recorder(directory, {'test_name': 'headers'})
   recorder.close()
   for filename, key, label in [
    ('samples.csv', 'ap_snr', '岸端信噪比'),
    ('gps.csv', 'gps_latitude', '船端纬度／度'),
    ('events.csv', 'event', '事件类型'),
   ]:
    with self.subTest(filename=filename):
     with (recorder.folder / filename).open(encoding='utf-8-sig', newline='') as stream:
      headers = next(csv.reader(stream))
      self.assertIn(f'{key}（{label}）', headers)
      self.assertTrue(all('（' in header and header.endswith('）') for header in headers))
      stream.seek(0)
      self.assertIn(key, core.read_recording_csv(stream).fieldnames)
 def test_band_telemetry_is_exported_and_missing_fields_are_blank(self):
  raw = {'ap_lfs_high_band_chan_snr': '11', 'dev_lfs_low_band_gain_b': '66'}
  sample = core.snapshot(raw, [1], None, 1)
  with tempfile.TemporaryDirectory() as directory:
   recorder = core.Recorder(Path(directory), {'test_name': 'RF'})
   recorder.write(sample)
   recorder.close()
   with (recorder.folder / 'samples.csv').open(encoding='utf-8-sig') as stream:
    row = next(core.read_recording_csv(stream))
  self.assertEqual(row['ap_lfs_high_band_chan_snr'], '11')
  self.assertEqual(row['dev_lfs_low_band_gain_b'], '66')
  self.assertEqual(row['dev_lfs_high_band_gain_a'], '')
 def test_scan_marker_uses_device_channel_index(self):
  scan={'frequencies_khz':[2400000,2455000,5730000],'values':[-80,-90,-100]}
  self.assertEqual(core.scan_current_index({'scan':scan,'ap_tx_chan':1,'ap_tx_freq_khz':5291250}),1)
  self.assertEqual(core.scan_current_index({'scan':scan,'ap_tx_chan':1,'ap_tx_freq_khz':5730000}),1)
  for invalid in (None, -1, 3, 1.5):
   self.assertIsNone(core.scan_current_index({'scan':scan,'ap_tx_chan':invalid}))
 def test_json_fragmentation_and_coalescing(self):
  d=core.JsonStream(); self.assertEqual(d.feed(b'{\n"cmd":"A",'),[])
  self.assertEqual(d.feed(b'"args":["x}y"]}\r\n{"cmd":"B"}'),[{'cmd':'A','args':['x}y']},{'cmd':'B'}])
 def test_complete_document_before_partial_utf8(self):
  d=core.JsonStream();tail='中'.encode('utf-8')
  self.assertEqual(d.feed(b'{"cmd":"A"}{"text":"'+tail[:1]),[{'cmd':'A'}])
  self.assertEqual(d.feed(tail[1:]+b'"}'),[{'text':'中'}])
 def test_disconnected_raw_is_retained_but_invalid(self):
  s=core.snapshot({'ap_snr':'0','dev_tx_mcs':'23','ap_tx_chan':'4','ap_tx_freq_khz':'2444000'},[0,47,2],None,1.0)
  self.assertFalse(s['radio_connected']); self.assertFalse(s['link_valid'])
  self.assertIsNone(s['dev_tx_mcs'])
  self.assertEqual(s['raw']['dev_tx_mcs'],'23')
  self.assertIsNone(s['ap_snr'])
  self.assertEqual(s['ap_frequency_mhz'],2444);self.assertIsNone(s['signal_score'])
 def test_connected_ldpc_and_mcs_keep_raw_numeric_magnitude(self):
  s=core.snapshot({'ap_ldpc_err':'5585','dev_tx_mcs':'9'},[1],None,1.0)
  self.assertEqual(s['ap_ldpc_err'],5585)
  self.assertEqual(s['dev_tx_mcs'],9)
  self.assertEqual(s['raw']['ap_ldpc_err'],'5585')
 def test_unknown_is_not_disconnected(self):
  s=core.snapshot({},None,None,1.0); self.assertIsNone(s['radio_connected']);self.assertIsNone(s['signal_score'])
 def test_quality_mapping(self):
  self.assertEqual(core.quality_score(0),0);self.assertEqual(core.quality_score(15),100)
  self.assertEqual(core.quality_score(7),42);self.assertIsNone(core.quality_score(None))
 def test_mismatched_scan_rejected(self):
  with self.assertRaises(ValueError):core.parse_scan(['1','32','1','2400000,2411000','-90'])
 def test_session_events_raw_and_safe_csv(self):
  with tempfile.TemporaryDirectory() as t:
   r=core.Recorder(Path(t),{'test_name':'=1+1','antenna':'中文天线','notes':'海试'})
   a=core.snapshot({'ap_tx_chan':'1','ap_tx_freq_khz':'2411000','ap_snr':'7'},[1],None,1)
   b=core.snapshot({'ap_tx_chan':'2','ap_tx_freq_khz':'2422000','ap_snr':'9'},[1],None,2)
   r.write(a);r.write(b);r.annotate('=危险公式');folder=r.folder;r.close()
   with (folder/'samples.csv').open(encoding='utf-8-sig') as f:rows=list(core.read_recording_csv(f))
   self.assertEqual(len(rows),2);self.assertEqual(rows[0]['test_name'],"'=1+1")
   with (folder/'events.csv').open(encoding='utf-8-sig') as f:events=list(core.read_recording_csv(f))
   self.assertIn('CHANNEL_CHANGE',[e['event'] for e in events]);self.assertEqual(next(e for e in events if e['event']=='MARK')['detail'],"'=危险公式")
   self.assertEqual(len((folder/'raw.jsonl').read_text(encoding='utf-8').splitlines()),2)
 def test_usb_gap_does_not_count_as_radio_loss(self):
  e=core.EventTracker()
  a=core.snapshot({},[1],None,1);self.assertEqual(e.update(a),[])
  missing=core.missing_snapshot('USB故障',2)
  self.assertEqual([v[0] for v in e.update(missing)],['SOURCE_LOST'])
  self.assertEqual([v[0] for v in e.update(a)],['SOURCE_RECOVERED'])
 def test_stop_event_uses_wall_duration_without_new_sample(self):
  from unittest.mock import patch
  with tempfile.TemporaryDirectory() as t,patch('time.monotonic') as clock:
   clock.return_value=100;r=core.Recorder(Path(t),{'test_name':'timing'})
   clock.return_value=105;r.write(core.snapshot({},[0],None,900))
   clock.return_value=115;r.annotate('waiting')
   clock.return_value=120;r.close()
   with (r.folder/'events.csv').open(encoding='utf-8-sig') as f:events=list(core.read_recording_csv(f))
   self.assertEqual(float(events[-1]['elapsed_s']),20)
   self.assertEqual(float(events[-2]['elapsed_s']),15)

if __name__=='__main__':unittest.main()


