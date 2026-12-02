import unittest,sys,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import tkinter as tk
from app import App
from core import read_recording_csv,snapshot

class Tests(unittest.TestCase):
 def setUp(self):
  self.root=tk.Tk();self.root.withdraw();self.app=App(self.root)
 def tearDown(self):
  if self.app.recorder:self.app.recorder.close()
  self.root.destroy()
 def test_gui_record_stop_and_mark(self):
  from types import SimpleNamespace
  with tempfile.TemporaryDirectory() as tmp:
   a=self.app;a.output=Path(tmp);a.worker=SimpleNamespace(interval=1.0,source=SimpleNamespace(serial='bench'))
   s=snapshot({'ap_tx_chan':'3','ap_tx_freq_khz':'2433000'},[0],None,10)
   a.last=s;a.test.set('窗口验证');a.toggle_record();folder=a.recorder.folder
   a.receive(s);a.mark.set('转向');a.annotate();a.toggle_record()
   self.assertIsNone(a.recorder)
   with (folder/'samples.csv').open(encoding='utf-8-sig') as f:rows=list(read_recording_csv(f))
   self.assertEqual(len(rows),1);self.assertEqual(rows[0]['link_valid'],'False')
   self.assertEqual(a.record_btn.cget('text'),'开始记录')
 def test_missing_value_does_not_display_old_channel(self):
  from core import missing_snapshot
  a=self.app;a.show_sample(snapshot({'ap_tx_chan':'3'},[0],None,1));self.assertEqual(a.channel.get(),'CH 3')
  a.show_sample(missing_snapshot('USB',2));self.assertEqual(a.channel.get(),'—')
 def test_disconnected_sky_values_are_blank(self):
  a=self.app;a.show_sample(snapshot({'dev_tx_mcs':'23'},[0],None,1))
  self.assertEqual(a.table.item(a.table_ids['tx_mcs'],'values')[2],'—')
  self.assertIn('无效',a.table.item(a.table_ids['valid'],'values')[2])
 def test_chart_keeps_isolated_samples_before_gaps(self):
  from core import missing_snapshot
  p=self.app.plot;p.winfo_width=lambda:600;p.winfo_height=lambda:300
  p.show([snapshot({'ap_snr':'7'},[1],None,1),missing_snapshot('usb',2),snapshot({'ap_snr':'9'},[1],None,3),missing_snapshot('usb',4)],'signal_score')
  self.assertEqual(sum(p.type(i)=='oval' for i in p.find_all()),2)
 def test_recording_reference_survives_worker_removal(self):
  a=self.app
  class Vanishing:
   folder=Path('test')
   @property
   def count(self):a.recorder=None;return 1
  a.recorder=Vanishing();a.tick();self.assertIn('1 条',a.saving.get())
 def test_same_gps_view_not_redrawn_without_change(self):
  from unittest.mock import Mock
  a=self.app;a.gps_pane.track.draw=Mock();a.refresh_gps();a.refresh_gps()
  self.assertLessEqual(a.gps_pane.track.draw.call_count,1)
 def test_load_gps_history_parses_ages_and_independent_track(self):
  from unittest.mock import patch
  from core import Recorder
  from gps import GpsStore
  from test_gps import packet
  with tempfile.TemporaryDirectory() as d:
   r=Recorder(Path(d),{'test_name':'history'});store=GpsStore();g=store.ingest(packet(),10,.1)
   s=snapshot({},[1],None,1);s.update(g);r.write(s);r.write_gps(g);r.write_gps(g);folder=r.folder;r.close()
   with patch('app.filedialog.askopenfilename',return_value=str(folder/'samples.csv')),patch('app.messagebox.showerror') as errors:self.app.load_history()
   errors.assert_not_called();self.assertEqual(len(self.app.gps_pane.track.rows),2)
 def test_display_queue_never_raises_full(self):
  import queue
  from unittest.mock import Mock
  a=self.app;a.q=Mock();a.q.put_nowait.side_effect=queue.Full;a.q.get_nowait.return_value=('sample',{})
  a.enqueue(('sample',{}))
 def test_gps_only_recording_and_history(self):
  from unittest.mock import patch
  from types import SimpleNamespace
  from gps import GpsStore
  from test_gps import packet
  with tempfile.TemporaryDirectory() as d:
   a=self.app;a.output=Path(d);a.gps_worker=SimpleNamespace(url='http://127.0.0.1:8767/gps',stop_event=SimpleNamespace(is_set=lambda:False))
   a.toggle_record();self.assertIsNotNone(a.recorder);folder=a.recorder.folder
   a.receive_gps(GpsStore().ingest(packet(),10,.1));a.toggle_record();a.gps_worker=None
   with patch('app.filedialog.askopenfilename',return_value=str(folder/'samples.csv')),patch('app.messagebox.showerror') as errors:a.load_history()
   errors.assert_not_called();self.assertEqual(len(a.gps_pane.track.rows),1)
 def test_cannot_start_record_while_gps_stopping(self):
  from types import SimpleNamespace
  from unittest.mock import patch
  a=self.app;a.gps_worker=SimpleNamespace(stop_event=SimpleNamespace(is_set=lambda:True))
  with patch('app.messagebox.showinfo') as info:a.toggle_record()
  self.assertIn('定位',str(info.call_args));self.assertIsNone(a.recorder)

if __name__=='__main__':unittest.main()


