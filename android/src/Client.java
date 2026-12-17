package local.shiguang.album;

import android.content.*;
import android.database.Cursor;
import android.graphics.*;
import android.net.*;
import android.os.*;
import android.provider.*;
import java.io.*;
import java.net.Proxy;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.util.*;
import javax.net.ssl.*;
import org.json.*;

final class Client {
    final Peer peer;
    final Context context;
    final ContentResolver resolver;
    private final Set<HttpsURLConnection> active=Collections.synchronizedSet(new HashSet<>());
    private final Set<String> uploaded=new HashSet<>();
    volatile boolean closed;
    interface Progress {void update(int progress);}
    static final int MAX=64*1024*1024;

    static final class Failure extends IOException { Failure(String msg){super(msg);} }
    static String problem(Exception e) {
        if(e instanceof Failure)return e.getMessage();
        if(e instanceof SSLException || e instanceof GeneralSecurityException)return "证书验证失败，请核对手机时间并重新扫码";
        if(e instanceof SecurityException)return "未获得文件或局域网使用权限";
        if(e instanceof FileNotFoundException)return "文件已离线，或存储空间不足";
        if(e instanceof JSONException)return "电脑端版本不匹配，请更新后重试";
        if(e instanceof java.net.SocketTimeoutException)return "连接超时，请检查电脑端服务和网络或私人 VPN";
        if(e instanceof IllegalArgumentException)return "配对码格式不正确，请重新扫码";
        return "连接或读写失败，请检查电脑、网络或私人 VPN 和可用空间";
    }
    Client(Context app,Peer peer){
        this.context=app.getApplicationContext();
        this.resolver=context.getContentResolver();
        this.peer=peer;
    }
    void close(){
        closed=true;
        new Thread(()->{
            HttpsURLConnection[] pending;
            synchronized(active){pending=active.toArray(new HttpsURLConnection[0]);}
            for(HttpsURLConnection c:pending)c.disconnect();
        }).start();
    }
    private HttpsURLConnection wifiConnection(String path)throws IOException{
        ConnectivityManager cm=(ConnectivityManager)context.getSystemService(Context.CONNECTIVITY_SERVICE);
        Network wifi=null;
        for(Network n:cm.getAllNetworks()){
            NetworkCapabilities cap=cm.getNetworkCapabilities(n);
            if(cap!=null && cap.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) &&
               !cap.hasTransport(NetworkCapabilities.TRANSPORT_VPN)){wifi=n;break;}
        }
        if(wifi==null)throw new Failure("请把手机连到电脑所在的 Wi-Fi");
        return (HttpsURLConnection)wifi.openConnection(peer.url(path),Proxy.NO_PROXY);
    }
    private HttpsURLConnection open(String path)throws IOException{
        if(closed)throw new Failure("连接已关闭");
        // The system default route carries private VPN traffic even over cellular.
        // A temporary LAN session must stay bound to the physical Wi-Fi network.
        HttpsURLConnection c=peer.family
            ?(HttpsURLConnection)peer.url(path).openConnection(Proxy.NO_PROXY):wifiConnection(path);
        peer.secure(c);
        synchronized(active){
            if(closed){c.disconnect();throw new Failure("连接已关闭");}
            active.add(c);
        }
        return c;
    }
    private void end(HttpsURLConnection c){active.remove(c);c.disconnect();}
    private void check(HttpsURLConnection c)throws IOException{
        int status=c.getResponseCode();
        if(status==200||status==201)return;
        if(status==401||status==403)throw new Failure("配对已失效，请断开并重新扫码");
        if(status==404)throw new Failure("电脑上找不到此项目，请刷新后重试");
        if(status==409||status==416)throw new Failure("文件已变更，请先在电脑上刷新相册");
        if(status==429)throw new Failure("请求太频繁，请稍后重试");
        if(status==413)throw new Failure("超过电脑端的单张大小限制");
        if(status==415||status==422)throw new Failure("电脑端不支持此照片格式或分辨率");
        if(status==507)throw new Failure(peer.family?"家庭空间配额或电脑空间不足，请联系管理员":"电脑端存储空间不足");
        throw new Failure("电脑端请求失败（"+status+"）");
    }
    long copy(InputStream in,OutputStream out,long cap,Progress fn)throws IOException{
        byte[] buffer=new byte[65536];int n,prev=-1;long count=0;
        while((n=in.read(buffer))!=-1){
            if(closed||Thread.currentThread().isInterrupted())throw new InterruptedIOException();
            count+=n;
            if(count>cap)throw new Failure("文件超出允许大小");
            out.write(buffer,0,n);
            if(fn!=null){
                int v=(int)(count*100/Math.max(1,cap));
                if(v!=prev){prev=v;fn.update(v);}
            }
        }
        return count;
    }
    private byte[] read(HttpsURLConnection c,int limit)throws IOException{
        check(c);
        try(InputStream input=c.getInputStream();ByteArrayOutputStream out=new ByteArrayOutputStream()){
            copy(input,out,limit,null);return out.toByteArray();
        }
    }
    JSONObject get(String path)throws Exception{
        HttpsURLConnection c=open(path);
        int max=path.equals("/v1/map")||path.startsWith("/v1/groups?")?16:1;
        try{return new JSONObject(new String(read(c,max*1024*1024),StandardCharsets.UTF_8));}
        finally{end(c);}
    }
    Bitmap thumbnail(long id)throws IOException{
        HttpsURLConnection c=open("/v1/thumb/"+id);
        try{
            byte[] data=read(c,2*1024*1024);
            BitmapFactory.Options o=new BitmapFactory.Options();
            o.inJustDecodeBounds=true;
            BitmapFactory.decodeByteArray(data,0,data.length,o);
            if(o.outWidth<=0||o.outHeight<=0||o.outWidth>2048||o.outHeight>2048)return null;
            o.inJustDecodeBounds=false;o.inSampleSize=Math.max(1,Math.max(o.outWidth,o.outHeight)/240);
            return BitmapFactory.decodeByteArray(data,0,data.length,o);
        }finally{end(c);}
    }

    final class VideoSource extends android.media.MediaDataSource {
        private final VideoRanges ranges;
        private final String endpoint;
        private volatile HttpsURLConnection reading;
        private volatile boolean released;
        volatile String problem;

        VideoSource(Photo photo)throws IOException{
            if(!photo.video||photo.size<=0)throw new Failure("视频文件无效");
            endpoint=peer.videoPath(photo.id);
            ranges=new VideoRanges(photo.size,this::fetch);
        }
        private void fetch(long start,byte[] data,int bytes)throws IOException{
            if(released||closed)throw new InterruptedIOException();
            HttpsURLConnection connection=open(endpoint);
            reading=connection;
            try{
                if(released||closed)throw new InterruptedIOException();
                long last=start+bytes-1;
                connection.setRequestProperty("Range","bytes="+start+"-"+last);
                if(connection.getResponseCode()!=206){
                    check(connection);
                    throw new Failure("请更新电脑端以支持分段播放");
                }
                if(!VideoRanges.validRange(connection.getHeaderField("Content-Range"),
                        connection.getContentLengthLong(),start,bytes,ranges.size))
                    throw new Failure("视频范围已变更，请刷新列表");
                try(DataInputStream input=new DataInputStream(connection.getInputStream())){
                    input.readFully(data,0,bytes);
                }
            }finally{reading=null;end(connection);}
        }
        @Override public int readAt(long position,byte[] target,int offset,int length)throws IOException{
            if(released||closed)throw new InterruptedIOException();
            try{return ranges.read(position,target,offset,length);}
            catch(IOException ex){problem=Client.problem(ex);throw ex;}
        }
        @Override public long getSize(){return ranges.size;}
        @Override public void close(){
            released=true;
            HttpsURLConnection connection=reading;
            if(connection!=null)new Thread(connection::disconnect).start();
        }
    }
    // A private, short-lived cache file lets the decoder read dimensions and
    // EXIF without holding the full original in the heap or writing MediaStore.
    Bitmap preview(Photo photo,Progress progress)throws IOException{
        if(photo.size>128L*1024*1024)throw new Failure("原图较大，暂时只显示缩略图");
        File tmp=File.createTempFile("preview-",".tmp",context.getCacheDir());
        try{
            HttpsURLConnection c=open("/v1/photo/"+photo.id);
            try{
                check(c);
                if(c.getContentLengthLong()>=0 && c.getContentLengthLong()!=photo.size)
                    throw new Failure("原图已变动，请刷新图库");
                try(InputStream in=c.getInputStream();OutputStream out=new FileOutputStream(tmp)){
                    if(copy(in,out,photo.size,progress)!=photo.size)throw new Failure("大图加载中断");
                }
            }finally{end(c);}
            if(Thread.currentThread().isInterrupted())throw new InterruptedIOException();
            BitmapFactory.Options options=new BitmapFactory.Options();
            options.inJustDecodeBounds=true;
            BitmapFactory.decodeFile(tmp.getAbsolutePath(),options);
            int w=options.outWidth,h=options.outHeight;
            if(w<=0||h<=0||w>60000||h>60000||(long)w*h>150_000_000L)
                throw new Failure("手机不能预览此格式或尺寸，可保存原图");
            int sample=1;
            long maxPixels=Math.max(400000,Math.min(3200000,Runtime.getRuntime().maxMemory()/40));
            while((long)w*h>maxPixels*sample*sample || Math.max(w,h)>2400*sample)sample*=2;
            options.inSampleSize=sample;options.inJustDecodeBounds=false;
            options.inPreferredConfig=Bitmap.Config.ARGB_8888;
            int orientation=1;
            try{
                android.media.ExifInterface exif=new android.media.ExifInterface(tmp.getAbsolutePath());
                orientation=exif.getAttributeInt(android.media.ExifInterface.TAG_ORIENTATION,1);
            }catch(IOException ignored){}
            Bitmap raw=BitmapFactory.decodeFile(tmp.getAbsolutePath(),options);
            if(raw==null)throw new Failure("手机无法解码这张照片，可保存原图");
            if(orientation<2||orientation>8)return raw;
            float[][] transforms={null,null,{-1,0,0,1},{-1,0,0,-1},{1,0,0,-1},
                {0,1,1,0},{0,-1,1,0},{0,-1,-1,0},{0,1,-1,0}};
            float[] v=transforms[orientation];
            Matrix turn=new Matrix();turn.setValues(new float[]{v[0],v[1],0,v[2],v[3],0,0,0,1});
            Bitmap rotated=Bitmap.createBitmap(raw,0,0,raw.getWidth(),raw.getHeight(),turn,true);
            if(raw!=rotated)raw.recycle();
            return rotated;
        }catch(OutOfMemoryError tooBig){throw new Failure("可用内存较少，仅显示缩略图");}
        finally{tmp.delete();}
    }
    InputStream input(Uri uri)throws IOException{
        if(!"content".equals(uri.getScheme()))throw new Failure("请选择系统相册中的文件");
        InputStream in=resolver.openInputStream(uri);
        if(in==null)throw new Failure("无法读取照片");
        return in;
    }
    String photoName(Uri uri){
        try(Cursor cur=resolver.query(uri,new String[]{OpenableColumns.DISPLAY_NAME},null,null,null)){
            if(cur!=null && cur.moveToFirst() && !cur.isNull(0))return cur.getString(0);
        }catch(RuntimeException ignored){}
        String ext=android.webkit.MimeTypeMap.getSingleton().getExtensionFromMimeType(resolver.getType(uri));
        return "photo."+(ext==null?"jpg":ext);
    }
    boolean backup(Uri uri,Progress progress)throws Exception{
        String mime=resolver.getType(uri);
        if(mime==null||!mime.startsWith("image/"))throw new Failure("已跳过非照片文件");
        File stage=File.createTempFile("photo",".pending",context.getCacheDir());
        try {
            MessageDigest md=MessageDigest.getInstance("SHA-256");
            try(InputStream in=input(uri);DigestOutputStream out=new DigestOutputStream(new FileOutputStream(stage),md)){
                if(copy(in,out,MAX,null)==0)throw new Failure("文件为空");
            }
            String hash=Peer.hex(md.digest());
            if(uploaded.contains(hash))return true;
            String filename=photoName(uri);
            HttpsURLConnection c=open("/v1/backup");
            try {
                c.setRequestMethod("POST");c.setDoOutput(true);c.setFixedLengthStreamingMode(stage.length());
                c.setRequestProperty("Content-Type","application/octet-stream");
                c.setRequestProperty("X-File-Name",URLEncoder.encode(filename,"UTF-8").replace("+","%20"));
                c.setRequestProperty("X-SHA256",hash);
                try(InputStream in=new FileInputStream(stage);OutputStream out=c.getOutputStream()){
                    copy(in,out,stage.length(),progress);
                }
                JSONObject reply=new JSONObject(new String(read(c,65536),StandardCharsets.UTF_8));
                if(!hash.equals(reply.getString("sha256")))throw new Failure("电脑返回的照片校验码不匹配");
                boolean duplicate=reply.getBoolean("duplicate");
                uploaded.add(hash);
                return duplicate;
            }finally{end(c);}
        }finally{stage.delete();}
    }

    static class Photo {
        final String name,date,mime;
        final boolean video;
        final long id,size;
        Photo(JSONObject source)throws JSONException,IOException{
            id=source.getLong("id");size=source.getLong("size");
            video="video".equals(source.optString("kind","photo"));
            name=source.getString("name").replaceAll("[/\\\\\\p{Cntrl}:?*<>|\"]","_");
            String stamp=source.optString("taken","");
            date=stamp.substring(0,Math.min(10,stamp.length()));
            String ext=name.substring(name.lastIndexOf('.')+1).toLowerCase(Locale.ROOT);
            String type=android.webkit.MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext);
            mime=type!=null&&type.startsWith("image/")?type:"image/jpeg";
            if(id<=0||size<0||name.isEmpty())throw new Failure("文件信息不完整");
        }
    }
    void download(Photo photo, Uri destination, Progress progress)throws Exception{
        if(photo.video || photo.size<=0)throw new Failure("仅支持保存有效的照片原图");
        if(photo.size>1024L*1024*1024)throw new Failure("原图超过 1 GB");
        HttpsURLConnection c=open("/v1/photo/"+photo.id);
        Uri pending=null;
        try{
            check(c);
            if(c.getContentLengthLong()>=0 && c.getContentLengthLong()!=photo.size)
                throw new Failure("原图已变动，请在电脑上重新扫描");
            if(destination==null && Build.VERSION.SDK_INT>=29){
                ContentValues values=new ContentValues();
                values.put(MediaStore.Images.Media.DISPLAY_NAME,photo.name);
                values.put(MediaStore.Images.Media.MIME_TYPE,photo.mime);
                values.put(MediaStore.Images.Media.RELATIVE_PATH,Environment.DIRECTORY_PICTURES+"/拾光相册");
                values.put(MediaStore.Images.Media.IS_PENDING,1);
                pending=resolver.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI,values);
                destination=pending;
            }
            if(destination==null)throw new Failure("无法在相册中创建新照片");
            try(InputStream in=c.getInputStream();OutputStream out=resolver.openOutputStream(destination,"w")){
                if(out==null)throw new Failure("无法写入照片");
                if(copy(in,out,photo.size,progress)!=photo.size)throw new Failure("下载中断，请重试");
            }
            if(pending!=null){
                ContentValues commit=new ContentValues();commit.put(MediaStore.Images.Media.IS_PENDING,0);
                if(resolver.update(pending,commit,null,null)!=1)throw new Failure("相册保存失败");
                pending=null;
            }
        }finally{
            end(c);
            if(pending!=null)resolver.delete(pending,null,null);
        }
    }
}
