package local.shiguang.album;

import android.app.AlertDialog;
import android.content.Context;
import android.graphics.*;
import android.graphics.drawable.GradientDrawable;
import android.util.LruCache;
import android.view.*;
import android.widget.*;
import org.json.JSONArray;
import org.json.JSONObject;

import java.io.*;
import java.util.*;
import java.util.function.Consumer;
import java.util.zip.GZIPInputStream;

/** Local Natural Earth map. The host supplies authenticated thumbnails and opens a grid by key. */
public final class PhotoMapView extends LinearLayout {
    public interface Click {void pick(String key);}
    public interface CoverLoader {void load(long id, Consumer<Bitmap> ready);}

    private static final int BLUE=0xff356df3, INK=0xff354f69, WHITE=0xffffffff;
    private static final int SEA=0xffbfdeef, LAND=0xffe4efdc;
    private static volatile World world;
    private final float density;
    private final TextView summary, hint;
    private final MapSurface map;
    private final Click onPick;
    private final Camera camera=new Camera();
    private List<Spot> points=Collections.emptyList();
    private boolean loaded;
    private CoverLoader loader;
    private AlertDialog dialog;

    public PhotoMapView(Context context,JSONArray items,Click onPick) {
        super(context);
        this.onPick=onPick;
        density=getResources().getDisplayMetrics().density;
        setOrientation(VERTICAL);
        setBackgroundColor(WHITE);
        LinearLayout head=new LinearLayout(context);
        head.setGravity(Gravity.CENTER_VERTICAL);
        summary=control("加载地图…","查看地点列表",()->list(points));
        summary.setEnabled(false);
        summary.setSingleLine();
        summary.setGravity(Gravity.CENTER_VERTICAL);
        summary.setTextSize(13);
        summary.setTextColor(BLUE);
        summary.setBackgroundColor(WHITE);
        summary.setEllipsize(android.text.TextUtils.TruncateAt.END);
        head.addView(summary,new LayoutParams(0,dp(44),1));
        head.addView(control("全部","显示所有拍摄位置",()->mapFit()),dp(52),dp(40));
        head.addView(control("−","缩小地图",()->zoom(.5)),dp(42),dp(40));
        head.addView(control("+","放大地图",()->zoom(2)),dp(42),dp(40));
        addView(head,new LayoutParams(-1,dp(46)));
        map=new MapSurface(context);
        GradientDrawable bg=new GradientDrawable();
        bg.setCornerRadius(dp(16)); bg.setColor(SEA);
        map.setBackground(bg); map.setClipToOutline(true);
        addView(map,new LayoutParams(-1,0,1));
        hint=new TextView(context);
        hint.setTextSize(12);
        hint.setPadding(0,dp(5),0,dp(2));
        hint.setTextColor(0xff5f708c);
        hint.setGravity(Gravity.CENTER);
        hint.setText("拖动地图，双指缩放，点标记查看照片");
        addView(hint,new LayoutParams(-1,-2));
        // Parse geography and photo coordinates outside the UI thread. Only the
        // public map is shared by views; account-specific data lives in this view.
        new Thread(()->{
            List<Spot> result=new ArrayList<>();
            long count=0;
            for(int i=0;items!=null && i<items.length();i++){
                JSONObject entry=items.optJSONObject(i);
                if(entry==null) continue;
                double lat=entry.optDouble("lat"),lon=entry.optDouble("lon");
                String key=entry.optString("key","");
                int n=entry.optInt("count");
                if(key.isEmpty() || !(Math.abs(lon)<=180 && Math.abs(lat)<=90) || n<1) continue;
                result.add(new Spot(key,lat,lon,n,entry.optLong("cover")));
                count+=n;
            }
            result.sort((a,b)->Integer.compare(b.count,a.count));
            if(world==null){
                try(InputStream in=getContext().getAssets().open("world.ne")){
                    world=new World(in);
                } catch(IOException ignored){ /* Coordinate view and list still work. */ }
            }
            long total=count;
            post(()->{
                loaded=true;
                points=result;
                summary.setText(result.isEmpty()?"暂无定位":total+" 张 · "+result.size()+" 处 ›");
                summary.setContentDescription(total+" 张照片，"+result.size()+" 处，查看地点列表");
                summary.setEnabled(!result.isEmpty());
                if(result.isEmpty()) hint.setText("只有包含有效拍摄坐标的照片会显示在这里");
                else if(world==null) hint.setText("底图加载失败，仍可点标记或左上角的地点列表");
                mapFit();
            });
        },"AlbumMap").start();
    }

    private int dp(float value){return Math.round(value*density);}
    private TextView control(String title,String description,Runnable action){
        TextView b=new TextView(getContext());
        b.setGravity(Gravity.CENTER);
        b.setText(title); b.setContentDescription(description);
        b.setTextColor(INK); b.setTextSize(title.length()==1?22:14);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        b.setBackgroundResource(android.R.drawable.list_selector_background);
        b.setFocusable(true);
        b.setOnClickListener(v->action.run());
        return b;
    }
    private void mapFit(){
        if(map.getWidth()<=0 || map.getHeight()<=0) return;
        camera.fit(points,map.getWidth()/density,map.getHeight()/density);
        map.changed();
    }
    private void zoom(double factor){ map.adjust(factor,0,0); }
    public void setCoverLoader(CoverLoader loader){
        this.loader=loader;
        map.requestVisible();
    }

    private void list(List<Spot> spots){
        if(spots.isEmpty() || !isAttachedToWindow()) return;
        if(dialog!=null) dialog.dismiss();
        BaseAdapter adapter=new BaseAdapter(){
            public int getCount(){return spots.size();}
            public Spot getItem(int i){return spots.get(i);}
            public long getItemId(int i){return i;}
            public View getView(int index,View reused,ViewGroup parent){
                TextView cell=reused instanceof TextView?(TextView)reused:new TextView(getContext());
                Spot p=spots.get(index);
                cell.setPadding(dp(22),dp(12),dp(22),dp(12));
                cell.setTextSize(15);
                cell.setTextColor(INK);
                String city=world==null?"":world.nearest(p);
                cell.setText((city.isEmpty()?"拍摄地点":city+"附近")+"   ·   "+p.count+" 张\n"+
                        String.format(Locale.ROOT,"%.4f°%s   %.4f°%s",Math.abs(p.lat),p.lat<0?"S":"N",
                                Math.abs(p.lon),p.lon<0?"W":"E"));
                return cell;
            }
        };
        dialog=new AlertDialog.Builder(getContext()).setTitle("拍摄地点 · "+spots.size()+" 处")
                .setAdapter(adapter,(d,i)->onPick.pick(spots.get(i).key))
                .setNegativeButton("返回",null).show();
    }

    @Override protected void onDetachedFromWindow(){
        if(dialog!=null) dialog.dismiss();
        dialog=null;
        super.onDetachedFromWindow();
    }

    static final class Spot {
        final String key;
        final double x,y,lat,lon;
        final int count;
        final long cover;
        Spot(String key,double lat,double lon,int count,long cover){
            this.key=key; this.lat=lat; this.lon=lon; this.count=count; this.cover=cover;
            x=(lon+180)/360;
            double r=Math.toRadians(Math.min(85.0511,Math.max(-85.0511,lat)));
            y=.5-Math.log(Math.tan(Math.PI/4+r/2))/(2*Math.PI);
        }
    }

    static final class Cluster {
        final ArrayList<Spot> members=new ArrayList<>();
        double x,y;
        long n;
        void add(Spot p,double sx,double sy){
            x+=(sx-x)*p.count/(n+p.count); y+=(sy-y)*p.count/(n+p.count);
            n+=p.count; members.add(p);
        }
        boolean overlaps(double sx,double sy){
            return Math.abs(x-sx)<68 && Math.abs(y-sy)<62;
        }
        void merge(Cluster b){
            x+=(b.x-x)*b.n/(n+b.n); y+=(b.y-y)*b.n/(n+b.n);
            n+=b.n; members.addAll(b.members);
        }
    }

    /** World coordinates 0..1. Camera dimensions and gestures are in dp. */
    static final class Camera {
        static final double MAX=1<<24;
        double x=.5,y=.5,scale=512,min=150,w,h;
        static double wrap(double x){return x-Math.floor(x);}
        static double delta(double x){return x-Math.floor(x+.5);}
        void set(double cx,double cy){
            x=wrap(cx); y=Math.max(0,Math.min(1,cy));
        }
        void zoom(double factor,double anchorX,double anchorY){
            double old=scale;
            scale=Math.min(MAX,Math.max(min,scale*factor));
            set(x+anchorX*(1/old-1/scale),y+anchorY*(1/old-1/scale));
        }
        void fit(List<Spot> points,double width,double height){
            w=width; h=height; min=Math.max(32,Math.min(w-82,h-92));
            if(points.isEmpty()){
                set(.67,.42); scale=Math.max(min,w); return;
            }
            double[] xs=new double[points.size()];
            double top=1,bottom=0;
            int i=0;
            for(Spot p:points){
                xs[i++]=p.x;
                top=Math.min(top,p.y); bottom=Math.max(bottom,p.y);
            }
            Arrays.sort(xs);
            // Exclude the largest unused arc, so journeys across ±180° fit together.
            double gap=0,start=0;
            for(i=0;i<xs.length;i++){
                double next=(i+1<xs.length)?xs[i+1]:xs[0]+1;
                if(next-xs[i]>gap){gap=next-xs[i]; start=next;}
            }
            set(start+(1-gap)/2,(bottom+top)/2);
            double fit=Math.min((w-82)/Math.max(1e-9,1-gap),
                                Math.max(1,h-92)/Math.max(1e-9,bottom-top));
            scale=Math.max(min,Math.min(65536,fit));
        }
        ArrayList<Cluster> clusters(List<Spot> points){
            ArrayList<Cluster> groups=new ArrayList<>();
            double mx=Math.min(34,w/2),my=Math.min(33,h/2);
            for(Spot p:points){
                double sx=w/2+delta(p.x-x)*scale,sy=h/2+(p.y-y)*scale;
                if(sx<0 || sx>w || sy<0 || sy>h) continue;
                sx=Math.max(mx,Math.min(w-mx,sx)); sy=Math.max(my,Math.min(h-my,sy));
                Cluster found=null;
                for(int i=0;i<groups.size();i++){
                    Cluster c=groups.get(i);
                    if(c.overlaps(sx,sy)){ found=c; break; }
                }
                if(found==null){found=new Cluster(); groups.add(found);}
                found.add(p,sx,sy);
            }
            // Weighted centers drift during insertion; resolve any final collisions.
            boolean again;
            do {
                again=false;
                for(int i=0;i<groups.size();i++){
                    Cluster a=groups.get(i);
                    for(int j=groups.size()-1;j>i;j--){
                        Cluster b=groups.get(j);
                        if(a.overlaps(b.x,b.y)){a.merge(b); groups.remove(j); again=true;}
                    }
                }
            } while(again);
            groups.sort((a,b)->Long.compare(b.n,a.n));
            return groups;
        }
    }

    /** Geometry and Chinese labels are pre-projected in tools/prepare_map.py. */
    static final class Shape {
        final int[] coords;
        int x0=Integer.MAX_VALUE,y0=Integer.MAX_VALUE,x1,y1;
        Shape(DataInputStream in)throws IOException {
            coords=new int[in.readUnsignedShort()*2];
            for(int j=0;j<coords.length;j+=2){
                int x=coords[j]=in.readInt(),y=coords[j+1]=in.readInt();
                x0=Math.min(x0,x); x1=Math.max(x1,x);
                y0=Math.min(y0,y); y1=Math.max(y1,y);
            }
        }
    }
    static final class City {
        final double x,y;
        final int pop;
        final String name;
        City(DataInputStream in)throws IOException {
            x=in.readInt()/World.UNIT; y=in.readInt()/World.UNIT;
            pop=in.readInt();
            byte[] bytes=new byte[in.readUnsignedShort()];
            in.readFully(bytes);
            name=new String(bytes,"UTF-8");
        }
    }
    static final class World {
        static final double UNIT=1<<26;
        final Shape[][] layers=new Shape[4][];
        final City[] cities;
        World(InputStream stream)throws IOException {
            try(DataInputStream in=new DataInputStream(new BufferedInputStream(
                    new GZIPInputStream(stream,32768),32768))){
                if(in.readInt()!=0x4e453031) throw new IOException("地图数据版本不兼容");
                for(int l=0;l<layers.length;l++){
                    layers[l]=new Shape[in.readUnsignedShort()];
                    for(int i=0;i<layers[l].length;i++)layers[l][i]=new Shape(in);
                }
                cities=new City[in.readUnsignedShort()];
                for(int i=0;i<cities.length;i++) cities[i]=new City(in);
                if(in.read()!=-1) throw new IOException("地图数据有误");
            }
        }
        String nearest(Spot point){
            double limit=.002/Math.max(.09,Math.cos(Math.toRadians(point.lat)));
            double best=limit*limit;
            String found="";
            for(City city:cities){
                double dy=city.y-point.y;
                if(Math.abs(dy)>limit) continue;
                double dx=Camera.delta(city.x-point.x);
                if(dx*dx+dy*dy<best){best=dx*dx+dy*dy; found=city.name;}
            }
            return found;
        }
    }

    final class MapSurface extends View {
        final GestureDetector gestures;
        final ScaleGestureDetector pinch;
        final Paint paint=new Paint(Paint.ANTI_ALIAS_FLAG|Paint.FILTER_BITMAP_FLAG);
        final Path path=new Path();
        final ArrayList<RectF> occupied=new ArrayList<>();
        final Rect source=new Rect();
        final RectF frame=new RectF();
        ArrayList<Cluster> groups=new ArrayList<>();
        final LruCache<Long,Bitmap> thumbs=new LruCache<>(20);
        final HashSet<Long> requested=new HashSet<>();
        final HashSet<Long> missing=new HashSet<>();
        final Runnable fetch=this::requestVisible;
        int generation;
        boolean multi;

        MapSurface(Context context){
            super(context);
            setContentDescription("拍摄地点地图，点标记查看照片，上方可打开地点列表");
            setClickable(true);
            gestures=new GestureDetector(context,new GestureDetector.SimpleOnGestureListener(){
                @Override public boolean onDown(MotionEvent e){return true;}
                @Override public boolean onScroll(MotionEvent e1,MotionEvent e2,float dx,float dy){
                    if(!multi){
                        camera.set(camera.x+dx/density/camera.scale,camera.y+dy/density/camera.scale);
                        changed();
                    }
                    return true;
                }
                @Override public boolean onDoubleTap(MotionEvent e){
                    adjust(2,(e.getX()-getWidth()/2f)/density,(e.getY()-getHeight()/2f)/density);
                    return true;
                }
                @Override public boolean onSingleTapConfirmed(MotionEvent e){
                    if(!multi && isAttachedToWindow()){
                        performClick();
                        pick(e.getX()/density,e.getY()/density);
                    }
                    return true;
                }
            });
            pinch=new ScaleGestureDetector(context,new ScaleGestureDetector.SimpleOnScaleGestureListener(){
                @Override public boolean onScale(ScaleGestureDetector d){
                    adjust(d.getScaleFactor(),(d.getFocusX()-getWidth()/2f)/density,
                            (d.getFocusY()-getHeight()/2f)/density);
                    return true;
                }
            });
            pinch.setQuickScaleEnabled(false);
        }

        @Override public boolean performClick(){ super.performClick(); return true; }
        @Override public boolean onTouchEvent(MotionEvent event){
            int action=event.getActionMasked();
            if(action==MotionEvent.ACTION_DOWN){
                multi=false;
                getParent().requestDisallowInterceptTouchEvent(true);
            }
            if(event.getPointerCount()>1) multi=true;
            pinch.onTouchEvent(event);
            gestures.onTouchEvent(event);
            if(action==MotionEvent.ACTION_UP || action==MotionEvent.ACTION_CANCEL)
                getParent().requestDisallowInterceptTouchEvent(false);
            return true;
        }
        @Override protected void onSizeChanged(int w,int h,int oldW,int oldH){mapFit();}
        @Override protected void onAttachedToWindow(){
            super.onAttachedToWindow();
            postDelayed(fetch,170);
        }
        @Override protected void onDetachedFromWindow(){
            removeCallbacks(fetch);
            generation++; requested.clear(); missing.clear(); thumbs.evictAll();
            super.onDetachedFromWindow();
        }
        void pick(double x,double y){
            for(Cluster c:groups){
                if(Math.abs(x-c.x)>32 || Math.abs(y-c.y)>30) continue;
                if(c.members.size()==1) onPick.pick(c.members.get(0).key);
                else if(camera.scale>=Camera.MAX || camera.h<130) list(c.members);
                else {
                    double old=camera.scale;
                    camera.fit(c.members,camera.w,camera.h);
                    camera.scale=Math.min(Camera.MAX,Math.max(old*2.5,camera.scale));
                    changed();
                    hint.setText("已放大这一区域 · 点单个地点查看照片");
                }
                return;
            }
        }
        void adjust(double factor,double dx,double dy){
            camera.zoom(factor,dx,dy); changed();
        }
        void changed(){
            groups=camera.clusters(points);
            invalidate();
            removeCallbacks(fetch);
            postDelayed(fetch,180);
        }
        void requestVisible(){
            if(loader==null || !isAttachedToWindow()) return;
            int serial=generation;
            for(int i=0;i<Math.min(10,groups.size()) && requested.size()<2;i++){
                long id=groups.get(i).members.get(0).cover;
                if(id<=0 || thumbs.get(id)!=null || missing.contains(id) || !requested.add(id)) continue;
                loader.load(id,bitmap->post(()->{
                    if(serial!=generation) return;
                    requested.remove(id);
                    if(bitmap==null || bitmap.isRecycled()) missing.add(id);
                    else {
                        int side=Math.min(bitmap.getWidth(),bitmap.getHeight());
                        Bitmap crop=Bitmap.createBitmap(bitmap,(bitmap.getWidth()-side)/2,
                                (bitmap.getHeight()-side)/2,side,side);
                        int size=Math.min(144,dp(44));
                        thumbs.put(id,Bitmap.createScaledBitmap(crop,size,size,true));
                        invalidate();
                    }
                    removeCallbacks(fetch);
                    postDelayed(fetch,60);
                }));
            }
        }

        private int outside(double x,double y){
            return (x< -4?1:x>camera.w+4?2:0)|(y< -4?4:y>camera.h+4?8:0);
        }
        void geography(Canvas canvas,World geo){
            double s=camera.scale,unit=s/World.UNIT;
            // Show one continuous world even on a short landscape screen.
            double half=Math.min(camera.w/2,s/2);
            canvas.save();
            canvas.clipRect((float)(camera.w/2-half),0,(float)(camera.w/2+half),(float)camera.h);
            for(int n=0;n<4;n++){
                if(n==0?s>=3000:n==1?s<3000:s<1600) continue;
                paint.setColor(n<=1?LAND:n==2?SEA:0xff8cc6e2);
                paint.setStyle(n==3?Paint.Style.STROKE:Paint.Style.FILL);
                paint.setStrokeWidth(1.15f);
                double top=camera.h/2-camera.y*s;
                int first=(int)Math.floor(camera.x-half/s);
                int last=(int)Math.floor(camera.x+half/s);
                for(int copy=first;copy<=last;copy++){
                    double left=camera.w/2+(copy-camera.x)*s;
                    for(Shape shape:geo.layers[n]){
                        if(left+shape.x0*unit>camera.w || left+shape.x1*unit<0 ||
                                top+shape.y0*unit>camera.h || top+shape.y1*unit<0 ||
                                Math.max(shape.x1-shape.x0,shape.y1-shape.y0)*unit<.65) continue;
                        int[] coords=shape.coords;
                        path.rewind();
                        int lastCode=0,prevCode=0;
                        double prevX=0,prevY=0;
                        for(int i=0;i<coords.length;i+=2){
                            double x=left+coords[i]*unit,y=top+coords[i+1]*unit;
                            int code=outside(x,y);
                            if(i==0) path.moveTo((float)x,(float)y);
                            // Retain only the endpoints of runs wholly on one side
                            // of the viewport, even at street-scale magnification.
                            else if(i>2 && (lastCode&prevCode&code)==0)
                                path.lineTo((float)prevX,(float)prevY);
                            lastCode=prevCode; prevCode=code; prevX=x; prevY=y;
                        }
                        path.lineTo((float)prevX,(float)prevY);
                        if(n!=3) path.close();
                        canvas.drawPath(path,paint);
                    }
                }
            }
            canvas.restore();
            paint.setStyle(Paint.Style.FILL);
        }

        private void caption(Canvas canvas,String text,float x,float y,int color){
            paint.setStyle(Paint.Style.STROKE);
            paint.setStrokeWidth(2.6f); paint.setStrokeJoin(Paint.Join.ROUND);
            paint.setColor(0xd9ffffff); canvas.drawText(text,x,y,paint);
            paint.setStyle(Paint.Style.FILL);
            paint.setColor(color); canvas.drawText(text,x,y,paint);
        }

        private void places(Canvas canvas,World geo){
            paint.setTextSize(12);
            paint.setTypeface(Typeface.DEFAULT_BOLD);
            paint.setTextAlign(Paint.Align.LEFT);
            occupied.clear();
            for(Cluster c:groups){
                float x=(float)c.x,y=(float)c.y;
                occupied.add(new RectF(x-31,y-32,x+36,y+30));
            }
            int limit=camera.scale<1800?2000000:camera.scale<9000?300000:0;
            RectF box=new RectF();
            for(City city:geo.cities){
                if(city.pop<limit) break;
                float y=(float)(camera.h/2+(city.y-camera.y)*camera.scale);
                if(y<14 || y>camera.h-26)continue;
                float x=(float)(camera.w/2+Camera.delta(city.x-camera.x)*camera.scale);
                if(x<3 || x>camera.w-15)continue;
                float width=paint.measureText(city.name);
                float label=x+width+7<camera.w?x+5:x-width-5;
                if(label<3) continue;
                box.set(Math.min(label,x)-8,y-12,Math.max(x,label+width)+8,y+12);
                boolean free=true;
                for(RectF rect:occupied) if(RectF.intersects(rect,box)){free=false; break;}
                if(!free) continue;
                occupied.add(new RectF(box));
                paint.setColor(0xff688095);
                canvas.drawCircle(x,y,1.9f,paint);
                caption(canvas,city.name,label,y+4,0xff425f70);
            }
        }

        private void marker(Canvas canvas,Cluster c){
            float x=(float)c.x,y=(float)c.y;
            Bitmap thumb=thumbs.get(c.members.get(0).cover);
            boolean image=thumb!=null && !thumb.isRecycled();
            String count=Long.toString(c.n);
            paint.setTypeface(Typeface.DEFAULT_BOLD);
            paint.setTextAlign(Paint.Align.CENTER);
            paint.setTextSize(image?11:13);
            float badge=Math.max(image?10:17,paint.measureText(count)/2+5);
            if(image){
                frame.set(x-20,y-20,x+20,y+20);
                paint.setColor(0x33234a6d); canvas.drawRoundRect(x-23,y-21,x+23,y+25,13,13,paint);
                paint.setColor(WHITE); canvas.drawRoundRect(x-22,y-22,x+22,y+22,12,12,paint);
                path.rewind();
                path.addRoundRect(frame,10,10,Path.Direction.CW);
                canvas.save(); canvas.clipPath(path);
                source.set(0,0,thumb.getWidth(),thumb.getHeight());
                canvas.drawBitmap(thumb,source,frame,paint);
                canvas.restore();
                x+=30-badge; y-=17;
            }
            float r=image?9:17;
            if(!image){
                paint.setColor(0x27356df3);
                canvas.drawRoundRect(x-badge-6,y-r-6,x+badge+6,y+r+6,r+6,r+6,paint);
            }
            paint.setColor(WHITE);
            canvas.drawRoundRect(x-badge-2,y-r-2,x+badge+2,y+r+2,r+2,r+2,paint);
            paint.setColor(c.members.size()>1?0xff245bd3:BLUE);
            canvas.drawRoundRect(x-badge,y-r,x+badge,y+r,r,r,paint);
            paint.setColor(WHITE); canvas.drawText(count,x,y+(image?4:4.5f),paint);
        }

        private void attribution(Canvas canvas){
            float height=(float)camera.h,width=(float)camera.w;
            double mPerDp=40075016.69/(Math.cosh((.5-camera.y)*2*Math.PI)*camera.scale);
            double base=Math.pow(10,Math.floor(Math.log10(mPerDp*76)));
            double meters=(5*base<=mPerDp*76?5:2*base<=mPerDp*76?2:1)*base;
            float length=(float)(meters/mPerDp);
            paint.setTypeface(Typeface.DEFAULT_BOLD);
            paint.setTextSize(10);
            paint.setTextAlign(Paint.Align.RIGHT);
            caption(canvas,"离线地图 · Natural Earth",width-10,height-10,0xff46697b);
            if(width<235) return;
            paint.setTextAlign(Paint.Align.LEFT);
            String label=meters>=1000?(long)(meters/1000)+" km":(long)meters+" m";
            caption(canvas,label,11,height-13,0xff46697b);
            paint.setColor(0xff46697b); paint.setStrokeWidth(1.4f);
            canvas.drawLine(11,height-9,11+length,height-9,paint);
            canvas.drawLine(11,height-12,11,height-9,paint);
            canvas.drawLine(11+length,height-12,11+length,height-9,paint);
        }

        @Override protected void onDraw(Canvas canvas){
            super.onDraw(canvas);
            canvas.save();
            canvas.scale(density,density);
            if(world!=null){
                geography(canvas,world);
                if(!points.isEmpty()) places(canvas,world);
                attribution(canvas);
            }
            for(Cluster group:groups)marker(canvas,group);
            if(points.isEmpty()){
                float x=(float)(camera.w/2),y=(float)(camera.h/2);
                paint.setColor(0xf5ffffff);
                canvas.drawRoundRect(x-91,y-23,x+91,y+23,14,14,paint);
                paint.setTextAlign(Paint.Align.CENTER);
                paint.setTypeface(Typeface.DEFAULT_BOLD);
                paint.setTextSize(14);
                paint.setColor(INK);
                canvas.drawText(loaded?"暂无带定位的照片":"正在加载离线地图…",x,y+5,paint);
            }
            canvas.restore();
        }
    }
}
