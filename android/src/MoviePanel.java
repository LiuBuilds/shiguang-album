package local.shiguang.album;

import android.media.*;
import android.view.*;
import android.widget.*;
import java.util.Locale;
import static local.shiguang.album.AlbumActivity.*;

/** The decoder only receives bytes. It never sees pairing credentials or network URLs. */
final class MoviePanel extends LinearLayout implements SurfaceHolder.Callback {
    final AlbumActivity activity;
    final Client client;
    final Client.Photo item;
    final SurfaceView surface;
    final FrameLayout stage;
    final SeekBar seek;
    final Button pause;
    final TextView note;
    MediaPlayer player;
    Client.VideoSource source;
    boolean ready,closed;
    int width,height;
    final Runnable tick=new Runnable(){
        @Override public void run(){
            if(player==null||!ready||closed)return;
            try{
                int now=player.getCurrentPosition(),end=player.getDuration();
                if(!seek.isPressed())seek.setProgress(Math.max(0,now));
                note.setText(clock(now)+"  /  "+clock(end)+"    ·    局域网播放");
                postDelayed(this,500);
            }catch(IllegalStateException ignored){}
        }
    };

    MoviePanel(AlbumActivity a,Client.Photo photo,TextView caption){
        super(a);
        activity=a;client=a.client;item=photo;note=caption;
        setOrientation(VERTICAL);
        stage=new FrameLayout(a);
        activity.add(this,stage,F,0,0,1);
        surface=new SurfaceView(a);surface.setSecure(true);
        stage.addView(surface,new FrameLayout.LayoutParams(F,F,Gravity.CENTER));
        stage.addOnLayoutChangeListener((v,l,t,r,b,ol,ot,or,ob)->fit());
        LinearLayout tools=a.row(false);activity.add(this,tools,F,42,3,0);
        pause=a.button("暂停",false,this::toggle);activity.add(tools,pause,W,38,0,0);
        seek=new SeekBar(a);activity.add(tools,seek,0,42,8,1);
        seek.setContentDescription("视频进度");
        seek.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener(){
            public void onProgressChanged(SeekBar s,int value,boolean user){}
            public void onStartTrackingTouch(SeekBar s){}
            public void onStopTrackingTouch(SeekBar s){
                if(ready&&player!=null)player.seekTo(s.getProgress());
            }
        });
        controls(false);
        surface.getHolder().addCallback(this);
        note.setText("正在连接电脑视频…");
    }
    String clock(int ms){
        int s=Math.max(0,ms/1000);
        return String.format(Locale.ROOT,"%d:%02d",s/60,s%60);
    }
    void controls(boolean yes){ready=yes;activity.enable(pause,yes);seek.setEnabled(yes);}
    void toggle(){
        if(player==null||!ready)return;
        if(player.isPlaying())pause();
        else {player.start();pause.setText("暂停");}
    }
    void pause(){
        if(player!=null && ready && player.isPlaying()){
            player.pause();pause.setText("播放");
        }
    }
    void fit(){
        if(closed||width<=0||height<=0||stage.getWidth()==0||stage.getHeight()==0)return;
        float scale=Math.min((float)stage.getWidth()/width,(float)stage.getHeight()/height);
        int w=Math.round(width*scale),h=Math.round(height*scale);
        if(surface.getLayoutParams().width!=w||surface.getLayoutParams().height!=h)
            surface.setLayoutParams(new FrameLayout.LayoutParams(w,h,Gravity.CENTER));
    }
    @Override public void surfaceCreated(SurfaceHolder holder){
        if(closed||player!=null)return;
        try{
            source=client.new VideoSource(item);
            MediaPlayer p=new MediaPlayer();player=p;
            p.setAudioAttributes(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                .setContentType(AudioAttributes.CONTENT_TYPE_MOVIE).build());
            p.setDisplay(holder);
            p.setScreenOnWhilePlaying(true);
            p.setOnVideoSizeChangedListener((m,w,h)->{if(m==player){width=w;height=h;fit();}});
            p.setOnErrorListener((m,what,extra)->{
                if(m==player){
                    note.setText(source.problem==null?"无法播放此视频，请检查手机支持的格式和电脑连接。":source.problem);
                    release();
                }
                return true;
            });
            p.setOnInfoListener((m,what,extra)->{
                if(m!=player||!ready)return true;
                if(what==MediaPlayer.MEDIA_INFO_BUFFERING_START){
                    removeCallbacks(tick);note.setText("正在缓冲…");
                }else if(what==MediaPlayer.MEDIA_INFO_BUFFERING_END){removeCallbacks(tick);post(tick);}
                return true;
            });
            p.setOnPreparedListener(m->{
                if(m!=player||closed)return;
                controls(true);seek.setMax(Math.max(1,m.getDuration()));
                if(activity.foreground&&getWindowVisibility()==VISIBLE){m.start();pause.setText("暂停");}
                else pause.setText("播放");
                post(tick);
            });
            p.setOnCompletionListener(m->{if(m==player)pause.setText("重播");});
            p.setDataSource(source);p.prepareAsync();
        }catch(Exception ex){note.setText(Client.problem(ex));release();}
    }
    @Override public void surfaceChanged(SurfaceHolder holder,int format,int w,int h){}
    @Override public void surfaceDestroyed(SurfaceHolder holder){release();}
    void close(){closed=true;surface.getHolder().removeCallback(this);release();}
    void release(){
        removeCallbacks(tick);controls(false);
        MediaPlayer old=player;player=null;
        if(source!=null){source.close();source=null;}
        if(old!=null)new Thread(old::release).start();
    }
}
