import sys,os,unittest,io,json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import native_driver
from native_driver import NativeProtocol
class Process:
 def __init__(self,lines):self.stdout=io.StringIO(lines);self.stdin=io.StringIO()
class Tests(unittest.TestCase):
 def test_system_and_updated_apk_paths(self):
  layouts = [
   ('/system/app/Htool/Htool.apk', 'package:/system/app/Htool/Htool.apk'),
   ('/data/app/devicetool/base.apk',
    'package:/data/app/devicetool/base.apk\npackage:/data/app/devicetool/split_config.arm64_v8a.apk'),
  ]
  for expected, output in layouts:
   with self.subTest(apk=expected):
    self.assertEqual(native_driver.device_tool_apk(output), expected)
  with self.assertRaises(RuntimeError):
   native_driver.device_tool_apk('')
 def test_reply_correlated_to_request(self):
  p=Process('{"ready":true}\n{"cmd":"CMD_SOCKET_GET_STATUS","id":0,"args":["1","old"]}\n{"cmd":"CMD_SOCKET_GET_STATUS","id":1,"args":["1","new"]}\n')
  driver=NativeProtocol(p);driver.await_ready();r=driver.request('CMD_SOCKET_GET_STATUS')
  self.assertEqual(r['args'][1],'new')
 def test_native_failure_never_becomes_zero_measurements(self):
  p=Process('{"ready":true}\n{"cmd":"CMD_SOCKET_GET_STATUS","id":1,"args":["0"],"error":"native error"}\n')
  driver=NativeProtocol(p);driver.await_ready()
  with self.assertRaisesRegex(ValueError,'native error'):driver.request('CMD_SOCKET_GET_STATUS')
 def test_set_commands_rejected(self):
  p=Process('');driver=NativeProtocol(p)
  with self.assertRaises(ValueError):driver.request('CMD_SOCKET_START_PAIR')
  self.assertEqual(p.stdin.getvalue(),'')
if __name__=='__main__':unittest.main()


