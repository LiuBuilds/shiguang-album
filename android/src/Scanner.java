package local.shiguang.album;
import android.content.Context;
import android.graphics.*;
import android.hardware.Camera;
import android.view.TextureView;
import com.google.zxing.*;
import com.google.zxing.common.HybridBinarizer;
import com.google.zxing.qrcode.QRCodeReader;
import java.util.Collections;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;

@SuppressWarnings("deprecation")
final class Scanner extends TextureView implements TextureView.SurfaceTextureListener {
    interface Sink {void receive(String text);}
    private final Sink sink;
    private final ExecutorService decode=Executors.newSingleThreadExecutor();
    private final AtomicBoolean busy=new AtomicBoolean();
    private Camera camera;
    private volatile boolean stopped;

    Scanner(Context context,Sink listen){
        super(context);sink=listen;setSurfaceTextureListener(this);
    }
    @Override public void onSurfaceTextureAvailable(SurfaceTexture surface,int w,int h){
        if(stopped)return;
        try{
            camera=Camera.open();
            Camera.Parameters p=camera.getParameters();
            Camera.Size best=null;
            for(Camera.Size s:p.getSupportedPreviewSizes()){
                if(s.width>1440||s.height>1080)continue;
                if(best==null||best.width*best.height<s.width*s.height)best=s;
            }
            if(best!=null)p.setPreviewSize(best.width,best.height);
            if(p.getSupportedFocusModes().contains(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE))
                p.setFocusMode(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE);
            p.setPreviewFormat(ImageFormat.NV21);
            camera.setParameters(p);
            camera.setDisplayOrientation(h>=w?90:0);
            Camera.Size sz=camera.getParameters().getPreviewSize();
            camera.setPreviewTexture(surface);
            camera.setPreviewCallback((data,c)->{
                if(stopped||data==null||!busy.compareAndSet(false,true))return;
                byte[] plane=java.util.Arrays.copyOf(data,sz.width*sz.height);
                decode.execute(()->{
                    try{
                        PlanarYUVLuminanceSource gray=new PlanarYUVLuminanceSource(
                            plane,sz.width,sz.height,0,0,sz.width,sz.height,false);
                        Result result=new QRCodeReader().decode(new BinaryBitmap(new HybridBinarizer(gray)),
                            Collections.singletonMap(DecodeHintType.TRY_HARDER,Boolean.TRUE));
                        post(()->{if(!stopped)sink.receive(result.getText());});
                    }catch(Exception none){}finally{busy.set(false);}
                });
            });
            camera.startPreview();
        }catch(Exception unavailable){stop();post(()->sink.receive(null));}
    }
    void stop(){
        stopped=true;
        if(camera!=null){
            try{camera.setPreviewCallback(null);camera.stopPreview();}catch(RuntimeException ignore){}
            camera.release();camera=null;
        }
        decode.shutdownNow();
    }
    public boolean onSurfaceTextureDestroyed(SurfaceTexture surface){stop();return true;}
    public void onSurfaceTextureSizeChanged(SurfaceTexture surface,int w,int h){}
    public void onSurfaceTextureUpdated(SurfaceTexture surface){}
}
