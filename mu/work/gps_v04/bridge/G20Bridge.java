import java.io.*;
import java.lang.reflect.*;
import org.json.*;

/** USB-stdio bridge. Calls only native client lifecycle and GET methods. */
public class G20Bridge {
 static final int RECEIVER_SLOT=0;
 static Object helper;static ClassLoader loader;static long address;
 static Object call(String n,Class<?>[] types,Object... args)throws Exception{
  Method m=helper.getClass().getDeclaredMethod(n,types);m.setAccessible(true);return m.invoke(helper,args);
 }
 static Object get(Object obj,String n)throws Exception{return obj.getClass().getMethod(n).invoke(obj);}
 static Object query(String type,String method,int scanSlot)throws Exception{
  Class<?> c=Class.forName("com.skydroid.rcsdk.internal.product.ar8030."+type,true,loader);
  Object result=c.getConstructor().newInstance();int rc;
  // The vendor SDK uses -1 for the controller itself and a slot index for a remote receiver.
  if(type.equals("AR8030ChanInfo"))rc=(Integer)call(method,new Class<?>[]{long.class,int.class,c},address,scanSlot,result);
  else rc=(Integer)call(method,new Class<?>[]{long.class,c},address,result);
  if(rc!=0)throw new IOException(method+" failed rc="+rc);
  return result;
 }
 static String csv(Object array){
  StringBuilder s=new StringBuilder();int n=Array.getLength(array);
  for(int i=0;i<n;i++){if(i>0)s.append(',');s.append(Array.get(array,i));}return s.toString();
 }
 static JSONArray request(String cmd)throws Exception{
  JSONArray a=new JSONArray().put("1");
  if(cmd.equals("CMD_SOCKET_GET_STATUS")){
   Object r=query("AR8030Status","nativeGetStatus2",-1);
   return a.put(csv(get(r,"getLink_status_state"))).put(get(r,"getMac"));
  }
  if(cmd.equals("CMD_SOCKET_GET_1V1INFO")){
   Object r=query("AR80301V1Info","nativeGet1V1Info2",-1);JSONObject info=new JSONObject();
   for(Method m:r.getClass().getMethods()){
    String n=m.getName();if(m.getParameterTypes().length!=0||!(n.startsWith("getSelf_")||n.startsWith("getPeer_")))continue;
    String k=n.substring(3).replace("Self_","ap_").replace("Peer_","dev_");
    k=k.replace("ldpc_tlv_err_ratio","ldpc_err").replace("ldpc_num_err_ratio","ldpc_num");
    Object v=m.invoke(r);info.put(k,String.valueOf(v));
   }
   return a.put(info);
  }
  if(cmd.equals("CMD_SOCKET_RC_GET_CHANINFO")||cmd.equals("CMD_SOCKET_SKY_GET_CHANINFO")){
   int slot=cmd.equals("CMD_SOCKET_SKY_GET_CHANINFO")?RECEIVER_SLOT:-1;
   Object r=query("AR8030ChanInfo","nativeGetChanInfo2",slot);
   return a.put(String.valueOf(get(r,"getChan_num"))).put(String.valueOf(get(r,"getAuto_mode")))
    .put(csv(get(r,"getFreq"))).put(csv(get(r,"getPower")));
  }
  throw new IOException("Command not allowed");
 }
 public static void main(String[] args){
  try{
   Class<?> pc=Class.forName("dalvik.system.PathClassLoader");
   loader=(ClassLoader)pc.getConstructor(String.class,String.class,ClassLoader.class).newInstance(args[0],args[1],G20Bridge.class.getClassLoader());
   Class<?> c=Class.forName("com.skydroid.rcsdk.internal.product.ar8030.AR8030Helper",true,loader);
   c.getMethod("initGlobalVar").invoke(null);helper=c.getConstructor().newInstance();
   address=(Long)call("nativeCreate",new Class<?>[]{boolean.class,int.class},true,RECEIVER_SLOT);
   if(!Boolean.TRUE.equals(call("nativeStart",new Class<?>[]{long.class},address)))throw new IOException("Native client start failed");
   System.out.println(new JSONObject().put("ready",true).put("driver","vendor-native-stdio-v03"));System.out.flush();
   BufferedReader reader=new BufferedReader(new InputStreamReader(System.in,"UTF-8"));String line;
   while((line=reader.readLine())!=null){
    if(line.length()>8192)throw new IOException("Request too large");
    JSONObject req=new JSONObject(line);String cmd=req.optString("cmd");JSONObject response=new JSONObject().put("cmd",cmd).put("id",req.optLong("id"));
    try{response.put("args",request(cmd));}
    catch(Throwable e){response.put("args",new JSONArray().put("0")).put("error",e.toString());}
    System.out.println(response.toString());System.out.flush();
   }
  }catch(Throwable e){try{System.out.println(new JSONObject().put("fatal",e.toString()));System.out.flush();}catch(Exception ignored){}System.exit(2);}
  // Process-local handle and sockets are released by exit. No RF stop/reset calls.
  System.exit(0);
 }
}
