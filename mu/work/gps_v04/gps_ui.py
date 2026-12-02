"""GPS controls and offline relative trajectory view (no external map service)."""
import math,tkinter as tk
from tkinter import ttk,messagebox
from gps import RTK_FIX_LABELS,coordinates,east_north,finite

class Track(tk.Canvas):
 def __init__(self,parent):
  super().__init__(parent,bg='white',highlightthickness=0);self.rows=[];self.origin=None;self.current_valid=False;self.view_key=None
  self.bind('<Configure>',lambda e:self.draw())
 def show(self,rows,origin,current_valid=None):
  valid=bool(rows and rows[-1].get('gps_valid')) if current_valid is None else bool(current_valid)
  # The trajectory changes at receiver rate, not at the 150 ms status refresh rate.
  key=(len(rows),id(rows[0]) if rows else None,id(rows[-1]) if rows else None,origin,valid)
  self.rows=rows;self.origin=origin;self.current_valid=valid
  if key!=self.view_key:self.view_key=key;self.draw()
 def draw(self):
  self.delete('all');w,h=self.winfo_width(),self.winfo_height()
  if w<150 or h<100:return
  valid=[r for r in self.rows if r.get('gps_valid')]
  if not valid:
   self.create_text(w/2,h/2,text='等待有效定位 · 无效或过期位置不绘制',fill='#526579',font=('Microsoft YaHei UI',11));return
  center=self.origin or (valid[0]['gps_latitude'],valid[0]['gps_longitude'])
  points=[east_north(center,r['gps_latitude'],r['gps_longitude']) for r in valid]
  extent=max(10,max(max(abs(x),abs(y)) for x,y in points)*1.2)
  scale=min(w-100,h-100)/(2*extent);cx,cy=w/2,h/2
  for f in (-1,-.5,0,.5,1):
   x=cx+f*extent*scale;y=cy-f*extent*scale
   self.create_line(x,40,x,h-40,fill='#e4eaf0');self.create_line(45,y,w-30,y,fill='#e4eaf0')
  self.create_text(60,20,text='北 ↑    东 →    本地轨迹，无地图底图',anchor='w',fill='#526579',font=('Microsoft YaHei UI',9))
  self.create_text(60,h-17,text=f'中心至边界约 {extent:g} m · '+('岸端天线为原点' if self.origin else '图心为首个船位，仅作显示；尚未设置距离基准'),anchor='w',fill='#526579',font=('Microsoft YaHei UI',9))
  if self.origin:
   self.create_rectangle(cx-4,cy-4,cx+4,cy+4,fill='#172c40');self.create_text(cx+8,cy-10,text='岸端',anchor='w',fill='#172c40')
  prev=None;session=None
  for r in self.rows:
   if not r.get('gps_valid'):prev=None;continue
   if r.get('gps_session')!=session:prev=None
   session=r.get('gps_session')
   x,y=east_north(center,r['gps_latitude'],r['gps_longitude']);p=(cx+x*scale,cy-y*scale)
   score=r.get('signal_score');color='#8293a3' if score is None else ('#25835b' if score>=70 else ('#b57a12' if score>=35 else '#bd3434'))
   if prev:self.create_line(*prev,*p,fill=color,width=2)
   prev=p
  x,y=points[-1];x,y=cx+x*scale,cy-y*scale
  color='#1664b5' if self.current_valid else '#526579';label='船' if self.current_valid else '最后有效位置（当前定位不可用）'
  self.create_oval(x-5,y-5,x+5,y+5,fill=color,outline='white');self.create_text(x+9,y,text=label,anchor='w',fill=color)

class GpsPane(ttk.Frame):
 def __init__(self,parent,app):
  super().__init__(parent,padding=12);self.app=app
  self.host=tk.StringVar(value='192.168.100.2');self.port=tk.StringVar(value='8767')
  self.lat=tk.StringVar();self.lon=tk.StringVar();self.state=tk.StringVar(value='GPS：等待船端只读桥接')
  self.position=tk.StringVar(value='船位：—');self.age=tk.StringVar(value='船位数据距今（估算）：—');self.origin_text=tk.StringVar(value='岸端天线坐标未设置；不计算距离')
  self.rtk=tk.StringVar(value='RTK 定位解：—')
  first=ttk.Frame(self);first.pack(fill='x')
  ttk.Label(first,text='船控 n2n').pack(side='left');self.host_entry=ttk.Entry(first,textvariable=self.host,width=17);self.host_entry.pack(side='left',padx=5)
  ttk.Label(first,text='端口').pack(side='left');self.port_entry=ttk.Entry(first,textvariable=self.port,width=6);self.port_entry.pack(side='left',padx=5)
  self.toggle=ttk.Button(first,text='连接定位',command=app.start_gps);self.toggle.pack(side='left',padx=10)
  ttk.Label(self,textvariable=self.state,foreground='#1664b5').pack(anchor='w',pady=(12,4))
  ttk.Label(self,textvariable=self.position,font=('Microsoft YaHei UI',12,'bold')).pack(anchor='w',pady=4)
  ttk.Label(self,textvariable=self.age,foreground='#526579').pack(anchor='w',pady=4)
  ttk.Label(self,textvariable=self.rtk,foreground='#526579').pack(anchor='w',pady=4)
  origin=ttk.Frame(self);origin.pack(fill='x',pady=12)
  ttk.Label(origin,text='岸端纬度').pack(side='left');self.lat_entry=ttk.Entry(origin,textvariable=self.lat,width=15);self.lat_entry.pack(side='left',padx=5)
  ttk.Label(origin,text='岸端经度').pack(side='left');self.lon_entry=ttk.Entry(origin,textvariable=self.lon,width=15);self.lon_entry.pack(side='left',padx=5)
  self.apply=ttk.Button(origin,text='确认岸端坐标',command=self.apply_origin);self.apply.pack(side='left',padx=5)
  self.clear=ttk.Button(origin,text='清除',command=self.clear_origin);self.clear.pack(side='left')
  ttk.Label(self,textvariable=self.origin_text,foreground='#526579',wraplength=900).pack(anchor='w',pady=(0,6))
  ttk.Label(self,text='距岸为水平直线距离，优先使用有效的 RTK 固定解船位。下方轨迹使用 StdPosition 船位。',foreground='#526579',wraplength=900).pack(anchor='w',pady=4)
  self.track=Track(self);self.track.pack(fill='both',expand=True,pady=(8,0))
 def apply_origin(self):
  if self.app.recorder:return
  try:
   lat,lon=coordinates(self.lat.get(),self.lon.get());self.app.gps_store.set_origin(lat,lon)
  except ValueError as e:messagebox.showerror('岸端坐标无效',str(e));return
  self.origin_text.set(f'已确认岸端：{lat:.7f}, {lon:.7f} · 开始记录后固定；请确认这是遥控器天线位置')
  self.app.refresh_gps()
 def clear_origin(self):
  if self.app.recorder:return
  self.app.gps_store.clear_origin();self.origin_text.set('岸端天线坐标未设置；不计算距离');self.app.refresh_gps()
 def freeze(self,on):
  for widget in (self.host_entry,self.port_entry,self.toggle,self.lat_entry,self.lon_entry,self.apply,self.clear):widget.configure(state='disabled' if on else 'normal')
 def show(self,g):
  self.state.set('GPS：'+str(g.get('gps_reason','等待数据')))
  if g.get('gps_valid'):
   self.position.set(f"船位：{g['gps_latitude']:.7f}, {g['gps_longitude']:.7f}  · 定位状态 {g.get('gps_fix_status')}（NavSatFix）")
  else:self.position.set('船位：—（当前定位不可用）')
  age=finite(g.get('gps_age_s'));self.age.set('船位数据距今（估算）：'+(f'{age:.2f} s' if age is not None else '—'))
  status=g.get('rtk_fix_status')
  label='—' if status is None else RTK_FIX_LABELS.get(status,f'未知状态 {status}')
  diff_age=finite(g.get('rtk_diff_age_s'))
  correction='—' if diff_age is None else f'{diff_age:g} s'
  source={'RTK_FIXED':'RTK 固定解','STD_POSITION':'StdPosition'}.get(g.get('distance_source'),'—')
  self.rtk.set(f'RTK 定位解：{label}    差分龄期：{correction}    距离来源：{source}')
