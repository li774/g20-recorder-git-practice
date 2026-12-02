import json,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from core import Recorder,missing_snapshot,read_recording_csv
from gps import GpsStore
from test_gps import packet
class Tests(unittest.TestCase):
 def test_gps_recording_independent_of_radio_failure(self):
  with tempfile.TemporaryDirectory() as d:
   r=Recorder(Path(d),{'test_name':'GPS test','shore_origin':[31,121]})
   store=GpsStore();store.set_origin(31,121);g=store.ingest(packet(),received=10,rtt=.1)
   folder=r.folder
   try:r.write_gps(g);s=missing_snapshot('USB lost',1);s.update(g);r.write(s)
   finally:r.close()
   with (folder/'gps.csv').open(encoding='utf-8-sig') as f:a=list(read_recording_csv(f))
   with (folder/'samples.csv').open(encoding='utf-8-sig') as f:b=list(read_recording_csv(f))
   self.assertEqual(len(a),1);self.assertEqual(a[0]['gps_valid'],'True');self.assertEqual(a[0]['distance_m'],'0.0')
   self.assertEqual(b[0]['source_ok'],'False');self.assertEqual(b[0]['gps_valid'],'True')
   self.assertEqual(len((folder/'gps_raw.jsonl').read_text(encoding='utf-8').splitlines()),1)
if __name__=='__main__':unittest.main()
