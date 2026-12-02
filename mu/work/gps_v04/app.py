"""G20 USB link monitor — native Windows desktop application."""
import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
from collections import deque
from pathlib import Path
from tkinter import ttk,filedialog,messagebox
from core import BAND_METRICS,CONTROLLER_STATE_METRICS,Recorder,EventTracker,number,read_recording_csv,scan_current_index
from transport import Collector
from gps import GpsStore,GpsReceiver
from gps_ui import GpsPane

BASE=Path(sys.executable).parent if getattr(sys,'frozen',False) else Path(__file__).resolve().parent
BG='#eef3f7';PAPER='#ffffff';INK='#172c40';MUTED='#526579';BLUE='#1664b5';ORANGE='#b65317';GRID='#d9e2eb'

def fmt(v):
    if v is None or v=='':return '—'
    if isinstance(v,float):return f'{v:g}'
    return str(v)

class Plot(tk.Canvas):
    def __init__(self,parent):
        super().__init__(parent,bg=PAPER,highlightthickness=0)
        self.rows=[];self.metric='signal_score';self.x_mode='time';self.bind('<Configure>',lambda e:self.draw())
    def show(self,rows,metric):self.rows=rows;self.metric=metric;self.draw()
    def draw(self):
        self.delete('all');w,h=self.winfo_width(),self.winfo_height()
        if w<100 or h<100:return
        x0,y0,x1,y1=64,25,w-24,h-44
        metric=self.metric
        times = [
            number(s.get('elapsed_s', 0)) if self.x_mode != 'distance'
            else (number(s.get('distance_m')) if s.get('gps_valid') or s.get('distance_source') == 'RTK_FIXED' else None)
            for s in self.rows
        ]
        score_metric = metric in ('signal_score', 'signal_score_instant')
        fields=[metric] if score_metric else (['ap_tx_chan','dev_tx_chan'] if metric=='channel' else ['ap_'+metric,'dev_'+metric])
        values=[]
        for s,t in zip(self.rows,times):
            for f in fields:
                if t is not None and (s.get('link_valid') or f in ('ap_tx_chan',)) and number(s.get(f)) is not None:values.append(float(s[f]))
        if score_metric:low,high=0,100
        elif metric=='channel':low,high=0,31
        elif values:low,high=min(values)-2,max(values)+2
        else:low,high=0,30
        if low==high:high=low+1
        for i in range(5):
            y=y1-(y1-y0)*i/4;v=low+(high-low)*i/4
            self.create_line(x0,y,x1,y,fill=GRID)
            self.create_text(x0-9,y,text=f'{v:g}',anchor='e',fill=MUTED,font=('Segoe UI',9))
        if not self.rows:
            self.create_text((x0+x1)/2,(y0+y1)/2,text='连接遥控器后显示实时曲线，也可打开历史 samples.csv',fill=MUTED,font=('Microsoft YaHei UI',11));return
        axis_values=[t for t in times if t is not None]
        if not axis_values:
            self.create_text(w/2,h/2,text='暂无可关联的有效距离；请连接GPS并确认岸端坐标',fill=MUTED,font=('Microsoft YaHei UI',11));return
        t0,t1=min(axis_values),max(axis_values)
        if t1==t0:t1=t0+1
        for i in range(5):
            t=t0+(t1-t0)*i/4;x=x0+(x1-x0)*i/4
            self.create_text(x,y1+19,text=f'{t:.0f}'+('m' if self.x_mode=='distance' else 's'),fill=MUTED,font=('Segoe UI',9))
        for f,color in zip(fields,[BLUE,ORANGE]):
            segment=[];previous=None
            def draw_segment():
                if len(segment)>=4:self.create_line(*segment,fill=color,width=2)
                elif len(segment)==2:self.create_oval(segment[0]-2,segment[1]-2,segment[0]+2,segment[1]+2,fill=color,outline=color)
            for s,t in zip(self.rows,times):
                v=number(s.get(f));valid=s.get('link_valid') or (f=='ap_tx_chan' and s.get('source_ok'))
                sample_time=float(s.get('elapsed_s',0));gap=previous is not None and sample_time-previous>max(4,(float(self.rows[-1].get('elapsed_s',0))-float(self.rows[0].get('elapsed_s',0)))/max(1,len(times))*3)
                if t is None or v is None or not valid or gap:
                    draw_segment()
                    segment=[]
                if t is not None and v is not None and valid:segment.extend([x0+(t-t0)/(t1-t0)*(x1-x0),y1-(v-low)/(high-low)*(y1-y0)])
                previous=sample_time
            draw_segment()
        if not values:self.create_text((x0+x1)/2,(y0+y1)/2,text='暂无有效链路数据；未连接 / 数据缺失处不绘制曲线',fill=MUTED,font=('Microsoft YaHei UI',11))

class Spectrum(tk.Canvas):
    def __init__(self,parent,endpoint):
        super().__init__(parent,bg=PAPER,highlightthickness=0,height=150);self.sample=None
        self.endpoint = endpoint
        self.scan_key = 'dev_scan' if endpoint == 'dev' else 'scan'
        self.bind('<Configure>',lambda e:self.draw())
    def show(self,s):
        if (s.get('scan_attempted') is False and self.sample and s.get('source_ok')
                and (self.endpoint == 'ap' or s.get('link_valid'))):
            s = {**s, self.scan_key: self.sample.get(self.scan_key)}
        self.sample=s;self.draw()
    def draw(self):
        self.delete('all');w,h=self.winfo_width(),self.winfo_height();s=self.sample
        if w<150 or h<100:return
        scan=s.get(self.scan_key) if s and s.get('source_ok') else None
        if not scan:
            message = '船端未连接' if self.endpoint == 'dev' and s and s.get('radio_connected') is False else '暂无信道扫描数据'
            self.create_text(w/2,h/2,text=message,fill=MUTED,font=('Microsoft YaHei UI',12));return
        vals=scan['values'];freq=scan['frequencies_khz'];n=len(vals);x0,x1,y0,y1=62,w-20,30,h-68
        for v in (-110,-95,-80,-65,-50):
            y=y1-(v+110)/60*(y1-y0);self.create_line(x0,y,x1,y,fill=GRID)
            self.create_text(x0-8,y,text=str(v),anchor='e',fill=MUTED,font=('Segoe UI',9))
        step=(x1-x0)/n;best=min(range(n),key=lambda i:vals[i]);current=scan_current_index(s,self.endpoint)
        for i,v in enumerate(vals):
            color=BLUE if i==current else ('#2b7a56' if i==best else '#a5bacd')
            self.create_rectangle(x0+i*step+2,y1-(max(-110,min(-50,v))+110)/60*(y1-y0),x0+(i+1)*step-2,y1,fill=color,outline='')
            self.create_text(x0+(i+.5)*step,y1+14,text=str(i),fill=INK,font=('Segoe UI',8))
        marker = f'蓝：当前信道 {current} / 表内 {freq[current]/1000:g} MHz' if current is not None else '当前信道号不可用'
        self.create_text(x0,y1+42,anchor='w',text=f'{marker}    绿：扫描最小值    最小扫描项 {best} / {freq[best]/1000:g} MHz / {vals[best]}',fill=MUTED,font=('Microsoft YaHei UI',9))

class App:
    def __init__(self,root):
        self.root=root;root.title('G20 链路测试记录器 · USB + GPS v0.4');root.geometry('1280x850');root.minsize(1060,740);root.configure(bg=BG)
        self.q=queue.Queue(maxsize=2000);self.control_q=queue.SimpleQueue();self.worker=None;self.recorder=None;self.record_lock=threading.RLock()
        self.rows=deque(maxlen=1800);self.events=EventTracker();self.history=False;self.last=None;self.closing=False
        self.output=BASE/'records';self.last_folder=None;self.record_error=''
        self.gps_store=GpsStore();self.gps_worker=None;self.gps_rows=deque(maxlen=1800);self.last_gps_state=None
        self.distance=tk.StringVar(value='—（未设岸点）')
        self.adb=tk.StringVar(value=str(BASE/'adb'/'adb.exe') if (BASE/'adb'/'adb.exe').exists() else r'D:\桌面\scrcpy-win64-v3.3.4\adb.exe')
        self.serial=tk.StringVar();self.interval=tk.StringVar(value='0.5');self.test=tk.StringVar(value='天线测试');self.antenna=tk.StringVar();self.note=tk.StringVar();self.mark=tk.StringVar()
        self.usb=tk.StringVar(value='USB：未连接');self.radio=tk.StringVar(value='无线：等待数据');self.status=tk.StringVar(value='就绪 · 点击“连接遥控器”开始查看，点击“开始记录”才会保存数据。')
        self.score=tk.StringVar(value='—');self.channel=tk.StringVar(value='—');self.frequency=tk.StringVar(value='—');self.saving=tk.StringVar(value='未记录')
        style=ttk.Style();style.theme_use('clam')
        style.configure('.',font=('Microsoft YaHei UI',10),background=BG,foreground=INK)
        style.configure('TButton',padding=(12,7));style.configure('Accent.TButton',background=BLUE,foreground='white')
        style.map('Accent.TButton',background=[('active','#0e4d91'),('disabled','#b4c3d1')])
        style.configure('Treeview',background=PAPER,fieldbackground=PAPER,rowheight=29,font=('Microsoft YaHei UI',10))
        style.configure('Treeview.Heading',font=('Microsoft YaHei UI',10,'bold'),padding=6)
        style.configure('TNotebook',background=BG);style.configure('TNotebook.Tab',padding=(18,9))
        self.build();root.protocol('WM_DELETE_WINDOW',self.close);root.after(150,self.tick)
    def build(self):
        top=ttk.Frame(self.root,padding=(22,15));top.pack(fill='x')
        ttk.Label(top,text='G20 链路测试记录器',font=('Microsoft YaHei UI',19,'bold')).pack(side='left')
        ttk.Label(top,textvariable=self.usb,font=('Microsoft YaHei UI',10,'bold')).pack(side='right',padx=14)
        ttk.Label(top,textvariable=self.radio).pack(side='right',padx=14)
        bar=ttk.Frame(self.root,padding=(22,0,22,13));bar.pack(fill='x')
        ttk.Label(bar,text='ADB').pack(side='left');ttk.Entry(bar,textvariable=self.adb,width=43).pack(side='left',padx=6)
        ttk.Button(bar,text='选择',command=self.choose_adb).pack(side='left')
        ttk.Label(bar,text='设备序列号').pack(side='left',padx=(15,5));ttk.Entry(bar,textvariable=self.serial,width=13).pack(side='left')
        ttk.Label(bar,text='间隔 / 秒').pack(side='left',padx=(15,5));ttk.Combobox(bar,textvariable=self.interval,values=['0.5','1','2','5'],state='readonly',width=4).pack(side='left')
        self.connect_btn=ttk.Button(bar,text='连接遥控器',style='Accent.TButton',command=self.connect);self.connect_btn.pack(side='left',padx=10)
        body=ttk.Panedwindow(self.root,orient='horizontal');body.pack(fill='both',expand=True,padx=22,pady=(0,10))
        left=ttk.Frame(body,padding=(0,0,16,0));main=ttk.Frame(body);body.add(left,weight=0);body.add(main,weight=1)
        ttk.Label(left,text='本次测试',font=('Microsoft YaHei UI',13,'bold')).pack(anchor='w',pady=(2,12))
        self.meta_widgets=[]
        for title,var in [('测试名称',self.test),('天线型号 / 安装方式',self.antenna),('环境及其他备注',self.note)]:
            ttk.Label(left,text=title).pack(anchor='w',pady=(10,4));entry=ttk.Entry(left,textvariable=var,width=26);entry.pack(fill='x');self.meta_widgets.append(entry)
        ttk.Label(left,text='更换天线后，请另开一次记录。',foreground=MUTED).pack(anchor='w',pady=12)
        self.record_btn=ttk.Button(left,text='开始记录',style='Accent.TButton',command=self.toggle_record);self.record_btn.pack(fill='x',pady=(0,8))
        ttk.Label(left,textvariable=self.saving,wraplength=240,foreground=BLUE).pack(anchor='w',pady=5)
        ttk.Button(left,text='选择保存目录',command=self.choose_output).pack(fill='x',pady=4)
        ttk.Button(left,text='打开记录文件夹',command=self.open_folder).pack(fill='x',pady=4)
        ttk.Separator(left).pack(fill='x',pady=15)
        ttk.Label(left,text='测试事件标记',font=('Microsoft YaHei UI',11,'bold')).pack(anchor='w')
        ttk.Entry(left,textvariable=self.mark).pack(fill='x',pady=8)
        ttk.Button(left,text='保存标记',command=self.annotate).pack(fill='x')
        ttk.Button(left,text='打开历史 CSV',command=self.load_history).pack(fill='x',pady=(22,5))
        ttk.Label(left,text='USB与GPS独立采集。\n点击开始后统一保存。\n请先在GPS页确认岸端坐标。',foreground=MUTED,wraplength=240).pack(anchor='w',pady=13)
        summary=ttk.Frame(main,padding=(14,10));summary.pack(fill='x')
        for label,var in [('即时质量分',self.score),('岸端信道',self.channel),('岸端频率 / 频段',self.frequency),('距岸端 / 米',self.distance)]:
            f=ttk.Frame(summary);f.pack(side='left',expand=True,fill='x');ttk.Label(f,text=label,foreground=MUTED).pack(anchor='w');ttk.Label(f,textvariable=var,font=('Microsoft YaHei UI',18,'bold')).pack(anchor='w',pady=4)
        ttk.Label(main,text='即时质量分按本次岸端 SNR 换算，5 点均值可在变化曲线查看。',foreground=MUTED).pack(anchor='w',padx=14,pady=(0,10))
        notebook=ttk.Notebook(main);notebook.pack(fill='both',expand=True)
        trend=ttk.Frame(notebook);spec=ttk.Frame(notebook);table=ttk.Frame(notebook);ev=ttk.Frame(notebook)
        for frame,title in [(trend,'变化曲线'),(spec,'信道扫描'),(table,'实时参数'),(ev,'事件记录')]:notebook.add(frame,text=title)
        self.gps_pane=GpsPane(notebook,self);notebook.add(self.gps_pane,text='GPS / 距离 / 轨迹')
        tools=ttk.Frame(trend,padding=10);tools.pack(fill='x')
        self.metric=tk.StringVar(value='质量分（5点均值）');self.metrics={'即时质量分':'signal_score_instant','质量分（5点均值）':'signal_score','两端信噪比':'snr','两端天线 A':'gain_a','两端天线 B':'gain_b','两端 MCS':'tx_mcs','两端功率':'tx_power','信道切换':'channel'}
        self.metrics.update((title, key) for key, title in BAND_METRICS)
        combo=ttk.Combobox(tools,textvariable=self.metric,values=list(self.metrics),state='readonly',width=18);combo.pack(side='left');combo.bind('<<ComboboxSelected>>',lambda e:self.redraw())
        self.x_axis=tk.StringVar(value='时间');axis=ttk.Combobox(tools,textvariable=self.x_axis,values=['时间','距岸端距离'],state='readonly',width=12);axis.pack(side='left',padx=8);axis.bind('<<ComboboxSelected>>',lambda e:self.redraw())
        ttk.Label(tools,text='蓝：岸端G20    橙：船端 G12 RX',foreground=MUTED).pack(side='left',padx=8)
        self.plot=Plot(trend);self.plot.pack(fill='both',expand=True)
        ttk.Label(spec,text='两端扫描约每 2 秒更新。蓝色为当前发射信道，绿色为最近一次扫描的最小值。',foreground=MUTED,padding=10).pack(anchor='w')
        ground = ttk.LabelFrame(spec,text='地面端 · G20')
        ground.pack(fill='both',expand=True,padx=10,pady=(0,5))
        sky = ttk.LabelFrame(spec,text='天空端 · G12 RX')
        sky.pack(fill='both',expand=True,padx=10,pady=(0,10))
        self.spectrum=Spectrum(ground,'ap');self.spectrum.pack(fill='both',expand=True)
        self.dev_spectrum=Spectrum(sky,'dev');self.dev_spectrum.pack(fill='both',expand=True)
        table_body = ttk.Frame(table, padding=10)
        table_body.pack(fill='both', expand=True)
        self.table=ttk.Treeview(table_body,columns=('label','ap','dev'),show='headings',height=10)
        for col,text in [('label','测量项'),('ap','岸端 G20'),('dev','船端 G12 RX')]:self.table.heading(col,text=text);self.table.column(col,width=190,anchor='w')
        table_scroll = ttk.Scrollbar(table_body, orient='vertical', command=self.table.yview)
        self.table.configure(yscrollcommand=table_scroll.set)
        table_scroll.pack(side='right', fill='y')
        self.table.pack(side='left', fill='both', expand=True)
        self.table_ids={}
        primary_metrics = [('valid','链路数据有效'),('snr','信噪比'),('gain_a','天线 A（原值）'),('gain_b','天线 B（原值）'),('tx_mcs','MCS（芯片原值）'),('tx_power','功率（原值）'),('tx_chan','当前信道'),('frequency_mhz','频率 / MHz'),('band','频段'),('ldpc_err','LDPC err（原值）'),('ldpc_num','LDPC num（原值）')]
        for key,title in (*primary_metrics, *BAND_METRICS):
            self.table_ids[key]=self.table.insert('',tk.END,values=(title,'—','—'))
        self.log=ttk.Treeview(ev,columns=('time','event','detail'),show='headings')
        for col,title,width in [('time','时间',90),('event','事件',165),('detail','详情',450)]:self.log.heading(col,text=title);self.log.column(col,width=width,anchor='w')
        sb=ttk.Scrollbar(ev,orient='vertical',command=self.log.yview);self.log.configure(yscrollcommand=sb.set)
        sb.pack(side='right',fill='y');self.log.pack(fill='both',expand=True)
        footer=ttk.Label(self.root,textvariable=self.status,padding=(22,8),wraplength=1200,foreground=MUTED);footer.pack(fill='x')
    def choose_adb(self):
        name=filedialog.askopenfilename(title='选择 adb.exe',filetypes=[('ADB','adb.exe')])
        if name:self.adb.set(name)
    def choose_output(self):
        if self.recorder:messagebox.showinfo('正在记录','请先停止记录，再更换保存目录。');return
        name=filedialog.askdirectory(title='选择记录保存目录',initialdir=str(BASE))
        if name:self.output=Path(name);self.status.set('保存目录：'+name)
    def open_folder(self):
        folder=self.last_folder or self.output;folder.mkdir(parents=True,exist_ok=True);os.startfile(str(folder))
    def connect(self):
        if self.worker:
            if self.recorder:messagebox.showinfo('正在记录','请先停止记录，再停止采集。');return
            self.worker.stop();self.connect_btn.configure(state='disabled',text='正在停止…');self.root.after(200,self.wait_stop);return
        self.history=False;self.rows=deque(maxlen=1800);self.events=EventTracker();self.last=None
        self.log.delete(*self.log.get_children())
        self.worker=Collector(self.adb.get(),self.serial.get().strip(),float(self.interval.get()),
                              self.receive,on_preview=lambda sample:self.enqueue(('rf_preview',sample)))
        self.worker.start();self.connect_btn.configure(text='停止采集');self.usb.set('USB：连接中');self.status.set('正在读取遥控器本地状态接口…')
    def wait_stop(self):
        if self.worker and self.worker.is_alive():self.root.after(200,self.wait_stop);return
        self.worker=None;self.connect_btn.configure(text='连接遥控器',state='normal');self.usb.set('USB：已停止');self.radio.set('无线：未采集');self.last=None
        # Drain any samples collected before stopping to keep stopped state clear.
        while True:
            try:self.q.get_nowait()
            except queue.Empty:break
        self.show_sample(None)
    def receive(self,s):
        acquired = s.get('acquired_monotonic',time.monotonic())
        s={**s,**self.gps_store.fields(at=acquired)}
        with self.record_lock:
            if self.recorder and acquired >= self.recorder.started_at:
                try:self.recorder.write(s)
                except Exception as e:
                    try:self.recorder.close()
                    except Exception:pass
                    self.recorder=None;self.enqueue(('record_error',str(e)))
        self.enqueue(('sample',s))
    def enqueue(self,item):
        if item[0]=='record_error':self.control_q.put(item);return
        try:self.q.put_nowait(item)
        except queue.Full:
            # Persistence happens before the display queue, so only display frames can be dropped.
            try:self.q.get_nowait();self.q.put_nowait(item)
            except (queue.Empty,queue.Full):pass
    def toggle_record(self):
        with self.record_lock:
            if self.recorder:
                error=None
                try:self.recorder.close()
                except Exception as e:error=str(e);messagebox.showerror('保存异常',error)
                self.recorder=None;self.record_state(False,error);return
            if self.gps_worker and self.gps_worker.stop_event.is_set():
                messagebox.showinfo('定位正在停止','请等待定位停止完成，再开始记录。');return
            if self.history or not (self.worker or self.gps_worker):
                messagebox.showinfo('尚未采集','请先连接遥控器或定位来源，再开始记录。');return
            if not self.test.get().strip():messagebox.showinfo('测试名称','请填写测试名称。');return
            try:
                self.recorder=Recorder(self.output,{'test_name':self.test.get().strip(),'antenna':self.antenna.get(),
                    'notes':self.note.get(),'sample_interval_s':getattr(self.worker,'interval',None),'device_serial':getattr(getattr(self.worker,'source',None),'serial',None),
                    'shore_origin':self.gps_store.origin,'gps_endpoint':getattr(self.gps_worker,'url',None)})
            except Exception as e:messagebox.showerror('无法创建记录',str(e));return
            self.last_folder=self.recorder.folder;self.record_error='';self.record_state(True)
    def record_state(self,on,error=None):
        self.gps_pane.freeze(on)
        self.record_btn.configure(text='停止记录' if on else '开始记录')
        for w in self.meta_widgets:w.configure(state='disabled' if on else 'normal')
        if error:self.record_error=error;self.saving.set('记录已停止 · 写入失败\n部分文件可能不完整')
        elif not on:self.saving.set('记录已停止 · 文件已保存')
        else:self.status.set('记录位置：'+str(self.last_folder))
    def annotate(self):
        with self.record_lock:
            if not self.recorder:messagebox.showinfo('未记录','开始记录后可添加事件标记。');return
            text=self.mark.get().strip()
            if not text:return
            try:self.recorder.annotate(text)
            except Exception as e:messagebox.showerror('标记保存失败',str(e));return
            self.add_event('MARK',text);self.mark.set('')
    def add_event(self,event,detail,timestamp=None):
        titles={'SOURCE_LOST':'USB / 数据源中断','SOURCE_RECOVERED':'USB / 数据源恢复','RADIO_CONNECTED':'无线连接','RADIO_DISCONNECTED':'无线断连','CHANNEL_CHANGE':'信道切换','MARK':'手动标记'}
        stamp=timestamp[11:19] if timestamp else time.strftime('%H:%M:%S')
        self.log.insert('',0,values=(stamp,titles.get(event,event),detail))
        children=self.log.get_children()
        if len(children)>1000:self.log.delete(*children[1000:])
    def show_sample(self,s,update_scan=True):
        valid=bool(s and s.get('link_valid'));source=bool(s and s.get('source_ok'))
        self.score.set(fmt(s.get('signal_score_instant')) if valid else '—')
        self.channel.set('CH '+fmt(s.get('ap_tx_chan')) if source else '—')
        self.frequency.set((fmt(s.get('ap_frequency_mhz'))+' MHz · '+fmt(s.get('ap_band'))) if source else '—')
        for key,iid in self.table_ids.items():
            title=self.table.item(iid,'values')[0]
            if key=='valid':a=b='有效' if valid else '无效 / 未连接'
            else:
                a=fmt(s.get('ap_'+key)) if source and (valid or key in CONTROLLER_STATE_METRICS) else '—'
                b=fmt(s.get('dev_'+key)) if source and valid else '—'
            self.table.item(iid,values=(title,a,b))
        if update_scan:
            self.spectrum.show(s or {})
            self.dev_spectrum.show(s or {})
    def redraw(self):
        self.plot.x_mode='distance' if self.x_axis.get()=='距岸端距离' else 'time'
        self.plot.show(list(self.rows),self.metrics[self.metric.get()])
    def start_gps(self):
        if self.recorder:messagebox.showinfo('正在记录','定位来源在本次记录中固定，请先停止记录。');return
        if self.gps_worker:
            self.gps_worker.stop();self.gps_pane.toggle.configure(state='disabled',text='正在停止…');self.root.after(150,self.wait_gps_stop);return
        try:self.gps_worker=GpsReceiver(self.gps_pane.host.get().strip(),self.gps_pane.port.get(),self.gps_store,self.receive_gps)
        except Exception as e:messagebox.showerror('定位来源无效',str(e));return
        if self.history:
            self.rows=deque(maxlen=1800);self.gps_rows=deque(maxlen=1800);self.last=None;self.redraw();self.show_sample(None);self.log.delete(*self.log.get_children())
        self.history=False;self.gps_store.fail('连接定位中');self.gps_worker.start();self.gps_pane.toggle.configure(text='停止定位')
    def wait_gps_stop(self):
        if self.gps_worker and self.gps_worker.is_alive():self.root.after(150,self.wait_gps_stop);return
        self.gps_worker=None;self.gps_store.fail('定位接收已停止');self.gps_pane.toggle.configure(state='normal',text='连接定位');self.refresh_gps()
    def receive_gps(self,g):
        with self.record_lock:
            if self.recorder:
                try:self.recorder.write_gps(g)
                except Exception as e:
                    try:self.recorder.close()
                    except Exception:pass
                    self.recorder=None;self.enqueue(('record_error',str(e)))
        self.enqueue(('gps',g))
    def refresh_gps(self):
        if self.history:return
        g=self.gps_store.fields();self.gps_pane.show(g)
        self.distance.set(f"{g['distance_m']:.1f}" if g.get('distance_m') is not None else ('—（未设岸点）' if self.gps_store.origin is None else '—（GPS无效）'))
        self.gps_pane.track.show(list(self.gps_rows),self.gps_store.origin,g.get('gps_valid'))
    def tick(self):
        try:self.process_updates()
        except Exception as e:self.status.set('界面更新异常：'+str(e))
        finally:
            if not self.closing:self.root.after(150,self.tick)
    def process_updates(self):
        changed=False
        for _ in range(100):
            try:kind,value=self.control_q.get_nowait()
            except queue.Empty:
                try:kind,value=self.q.get_nowait()
                except queue.Empty:break
            if kind=='record_error':self.record_state(False,value);self.add_event('SAVE_ERROR',value);messagebox.showerror('记录已停止：写入失败',value);continue
            if self.history:continue
            if kind=='rf_preview':
                self.show_sample(value,update_scan=False)
                continue
            if kind=='gps':
                g=dict(value)
                g['signal_score']=self.last.get('signal_score') if self.last and self.last.get('link_valid') and time.monotonic()-self.last.get('acquired_monotonic',0)<3 else None
                self.gps_rows.append(g)
                state=(g.get('gps_source_ok'),g.get('gps_valid'),g.get('gps_session'))
                if state!=self.last_gps_state:self.add_event('GPS_VALID' if g.get('gps_valid') else 'GPS_INVALID',g.get('gps_reason',''));self.last_gps_state=state
                continue
            s=value;self.last=s;self.rows.append(s);changed=True
            self.usb.set('USB：正常' if s['source_ok'] else 'USB：异常 / 重试中')
            state=s['radio_connected'];self.radio.set('无线：已连接' if state is True else ('无线：未连接' if state is False else '无线：未知'))
            self.show_sample(s)
            for event,detail in self.events.update(s):self.add_event(event,detail,s['timestamp'])
            if not s['source_ok']:self.status.set('采集失败，将自动重试：'+s['error'])
            elif s.get('error'):self.status.set('质量参数正常，扫描不可用：'+s['error'])
            elif self.record_error:self.status.set('记录因写入失败已停止：'+self.record_error)
            elif self.recorder:self.status.set('记录位置：'+str(self.last_folder))
            else:self.status.set('实时查看中 · 原始数据已读取；点击“开始记录”保存。')
        if changed:self.redraw()
        self.refresh_gps()
        with self.record_lock:
            recorder=self.recorder
            if recorder:self.saving.set(f'记录中 · 信号 {recorder.count} 条 / GPS {getattr(recorder,"gps_count",0)} 条\n'+recorder.folder.name)
    def load_history(self):
        if self.worker or self.gps_worker or self.recorder:messagebox.showinfo('正在采集','请先停止记录、USB采集和定位接收，再打开历史 CSV。');return
        path=filedialog.askopenfilename(title='打开 samples.csv',initialdir=str(self.output if self.output.exists() else BASE),filetypes=[('CSV','*.csv')])
        if not path:return
        try:
            with open(path,encoding='utf-8-sig',newline='') as f:
                reader=read_recording_csv(f)
                if not {'elapsed_s','link_valid','source_ok'}.issubset(reader.fieldnames or []):raise ValueError('请选择本工具生成的 samples.csv')
                rows=[]
                for r in reader:
                    for k in ('source_ok','link_valid','gps_source_ok','gps_valid'):r[k]=r.get(k)=='True'
                    r['radio_connected']=None if not r.get('radio_connected') else r['radio_connected']=='True'
                    for k in list(r):
                        if k.endswith(('_ldpc_err','_ldpc_num')):
                            # Older recorders appended a percent sign without scaling.
                            r[k]=number((r[k] or '').removesuffix('%'))
                        elif k not in ('source_ok','link_valid','radio_connected') and (k.endswith(('_snr','_gain_a','_gain_b','_tx_mcs','_tx_power','_tx_chan','_frequency_mhz')) or k in ('signal_score','signal_score_instant','elapsed_s','distance_m','gps_age_s','gps_latitude','gps_longitude','gps_altitude','gps_fix_status','shore_latitude','shore_longitude','rtk_fix_status','rtk_age_s','rtk_diff_age_s','rtk_latitude','rtk_longitude')):r[k]=number(r[k])
                    rows.append(r)
                    if len(rows)>300000:raise ValueError('文件超过 30 万条，请用分析软件打开。')
            gps_rows=rows;gpspath=Path(path).with_name('gps.csv')
            if gpspath.exists():
                gps_rows=[]
                with gpspath.open(encoding='utf-8-sig',newline='') as f:
                    for r in read_recording_csv(f):
                        for k in ('gps_source_ok','gps_valid'):r[k]=r.get(k)=='True'
                        for k in ('elapsed_s','distance_m','gps_age_s','gps_latitude','gps_longitude','gps_altitude','gps_fix_status','shore_latitude','shore_longitude','rtk_fix_status','rtk_age_s','rtk_diff_age_s','rtk_latitude','rtk_longitude'):r[k]=number(r.get(k))
                        gps_rows.append(r)
                        if len(gps_rows)>300000:raise ValueError('定位文件超过30万条，请用分析软件打开。')
            if not rows and not gps_rows:raise ValueError('文件没有信号或定位样本')
            self.history=True;self.plot.show(rows,self.metrics[self.metric.get()]);self.rows=deque(rows,maxlen=300000)
            self.show_sample(rows[-1] if rows else None);self.usb.set('历史记录');self.radio.set('历史数据 · 非实时');self.status.set(f'历史：{path} · 信号 {len(rows)} 条 / GPS {len(gps_rows)} 条')
            last=gps_rows[-1] if gps_rows else rows[-1];origin=None if last.get('shore_latitude') is None or last.get('shore_longitude') is None else (last['shore_latitude'],last['shore_longitude'])
            self.gps_pane.show(last);self.distance.set(fmt(last.get('distance_m')));self.gps_pane.track.show(gps_rows,origin)
            self.log.delete(*self.log.get_children())
            evpath=Path(path).with_name('events.csv')
            if evpath.exists():
                with evpath.open(encoding='utf-8-sig',newline='') as f:
                    for e in read_recording_csv(f):self.add_event(e['event'],e['detail'],e['timestamp'])
        except Exception as e:messagebox.showerror('读取失败',str(e))
    def close(self):
        self.closing=True
        if self.worker:self.worker.stop()
        if self.gps_worker:self.gps_worker.stop()
        with self.record_lock:
            if self.recorder:
                try:self.recorder.close()
                except Exception as e:messagebox.showerror('结束记录时保存失败',str(e))
                self.recorder=None
        self.root.after(100,self.finish_close)
    def finish_close(self):
        if (self.worker and self.worker.is_alive()) or (self.gps_worker and self.gps_worker.is_alive()):self.root.after(100,self.finish_close)
        else:self.root.destroy()

if __name__=='__main__':
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:pass
    root=tk.Tk();app=App(root);root.after(300,app.start_gps);root.mainloop()
