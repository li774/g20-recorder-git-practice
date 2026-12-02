import unittest,sys,socket,threading,json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from transport import Protocol,READ_COMMANDS

class Tests(unittest.TestCase):
 def test_realtime_preview_arrives_before_scan_and_scans_can_be_skipped(self):
  from transport import UsbSource
  calls = []

  class Bridge:
   def request(self, cmd):
    calls.append(cmd)
    if cmd == 'CMD_SOCKET_GET_STATUS':
     return {'args': ['1', '1,47,2']}
    if cmd == 'CMD_SOCKET_GET_1V1INFO':
     return {'args': ['1', {'ap_snr': '15'}]}
    return {'args': ['1', '1', '1', '2400000', '-80']}

  source = UsbSource('unused')
  source.protocol = Bridge()
  source.scores.append(0)
  row = source.poll(1, on_preview=lambda data: calls.append(('preview', data['signal_score_instant'])))
  self.assertEqual(calls[2], ('preview', 100))
  self.assertEqual(row['signal_score'], 50)
  calls.clear()
  row = source.poll(1.5, scan_due=False)
  self.assertEqual(calls, ['CMD_SOCKET_GET_STATUS', 'CMD_SOCKET_GET_1V1INFO'])
  self.assertFalse(row['scan_attempted'])
  self.assertIsNone(row['scan'])
 def test_ship_scan_is_separate_and_optional(self):
  from transport import UsbSource
  from core import scan_current_index

  class Bridge:
   status = '1,47,2'
   ship_error = None

   def request(self, cmd):
    if cmd == 'CMD_SOCKET_GET_STATUS':
     return {'args': ['1', self.status]}
    if cmd == 'CMD_SOCKET_GET_1V1INFO':
     return {'args': ['1', {'ap_tx_chan': '0', 'dev_tx_chan': '1'}]}
    if cmd == 'CMD_SOCKET_RC_GET_CHANINFO':
     return {'args': ['1', '2', '1', '2400000,2411000', '-80,-90']}
    if cmd == 'CMD_SOCKET_SKY_GET_CHANINFO':
     if self.ship_error:
      raise self.ship_error
     return {'args': ['1', '2', '1', '2400000,2411000', '-95,-86']}
    raise AssertionError(cmd)

  source = UsbSource('unused')
  source.protocol = bridge = Bridge()
  sample = source.poll(1)
  self.assertEqual(sample['scan']['values'], [-80, -90])
  self.assertEqual(sample['dev_scan']['values'], [-95, -86])
  self.assertEqual(scan_current_index(sample), 0)
  self.assertEqual(scan_current_index(sample, 'dev'), 1)
  bridge.ship_error = ValueError('receiver scan unavailable')
  sample = source.poll(2)
  self.assertTrue(sample['source_ok'])
  self.assertEqual(sample['scan']['values'], [-80, -90])
  self.assertIsNone(sample['dev_scan'])
  self.assertIn('船端', sample['error'])
  bridge.status = '0,47,2'
  bridge.ship_error = AssertionError('ship scan should be skipped when disconnected')
  sample = source.poll(3)
  self.assertIsNone(sample['dev_scan'])
  self.assertEqual(sample['error'], '')
 def test_dead_scan_transport_never_reports_healthy_source(self):
  from transport import UsbSource
  class Fake:
   def request(self,cmd):
    if cmd=='CMD_SOCKET_GET_STATUS':return {'args':['1','1,47,2']}
    if cmd=='CMD_SOCKET_GET_1V1INFO':return {'args':['1',{'ap_snr':'9'}]}
    raise TimeoutError('USB lost during scan')
  s=UsbSource('unused');s.protocol=Fake()
  with self.assertRaises(ConnectionError):s.poll(1)
 def test_only_get_commands_allowed(self):
  a,b=socket.socketpair()
  try:
   p=Protocol(a)
   with self.assertRaises(ValueError):p.request('CMD_SOCKET_START_PAIR')
   with self.assertRaises(ValueError):p.request('CMD_SOCKET_SET_MAC')
  finally:a.close();b.close()
 def test_fragmented_json_with_unrelated_response(self):
  a,b=socket.socketpair();a.settimeout(1)
  def serve():
   try:
    b.recv(4096)
    b.sendall(b'{"cmd":"OTHER","args":[]}\r\n{\n"cmd":"CMD_SOCKET_GET_STATUS",')
    b.sendall(b'"args":["1","0,47,2"]}\r\n')
   finally:b.close()
  t=threading.Thread(target=serve);t.start()
  try:self.assertEqual(Protocol(a).request('CMD_SOCKET_GET_STATUS')['args'][1],'0,47,2')
  finally:a.close();t.join()
 def test_bad_optional_scan_preserves_primary_measurements(self):
  from transport import UsbSource
  class Fake:
   def request(self,cmd):
    if cmd=='CMD_SOCKET_GET_STATUS':return {'args':['1','1,47,2']}
    if cmd=='CMD_SOCKET_GET_1V1INFO':return {'args':['1',{'ap_snr':'9','ap_tx_chan':'4'}]}
    raise ValueError('扫描查询失败')
  s=UsbSource('unused');s.protocol=Fake();r=s.poll(1)
  self.assertTrue(r['source_ok']);self.assertTrue(r['link_valid']);self.assertEqual(r['ap_snr'],9)
  self.assertIsNone(r['scan']);self.assertIn('扫描',r['error'])
 def test_wireless_adb_endpoint_not_claimed_usb(self):
  from transport import UsbSource
  s=UsbSource('unused','192.168.1.10:5555');s.run_adb=lambda *args,**kw:'usbserial'
  with self.assertRaisesRegex(RuntimeError,'USB'):s.connect()

if __name__=='__main__':unittest.main()


