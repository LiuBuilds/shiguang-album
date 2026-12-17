package local.shiguang.album;

import android.text.TextUtils;
import android.view.*;
import android.widget.*;
import java.util.*;
import org.json.*;
import static local.shiguang.album.AlbumActivity.*;

/** Month headers and lazy rows avoid inflating every labelled person or month at once. */
final class LibraryGrid extends BaseAdapter {
    static final class Group {
        final String name;
        final long cover;
        final int count;
        final boolean automatic;
        Group(JSONObject obj)throws JSONException{
            name=obj.getString("name");cover=obj.optLong("cover",0);count=obj.getInt("count");
            automatic=obj.optBoolean("automatic",false);
        }
    }
    static final class Row {
        final String title;final int at,length;
        Row(String title,int at,int length){this.title=title;this.at=at;this.length=length;}
    }
    final AlbumActivity activity;
    final ArrayList<Row> rows=new ArrayList<>();
    List<Group> groups;
    int width,columns;
    LibraryGrid(AlbumActivity a){activity=a;}
    static String month(String stamp){
        if(stamp.length()<7||stamp.charAt(4)!='-')return "日期未知";
        return stamp.substring(0,4)+" 年 "+stamp.substring(5,7)+" 月";
    }
    void show(List<Group> covers){
        groups=covers;
        rebuild(activity.grid.getWidth());
        activity.grid.setSelection(0);
    }
    void resize(int newWidth){
        if(newWidth>0 && newWidth!=width)rebuild(newWidth);
    }
    void rebuild(int newWidth){
        width=newWidth;
        rows.clear();
        columns=Math.min(6, Math.max(groups==null?3:2,width / activity.dp(groups==null?100:148)));
        if(groups!=null){
            for(int i=0;i<groups.size();i+=columns)rows.add(new Row(null,i,Math.min(columns,groups.size()-i)));
        }else {
            List<Client.Photo> photos=activity.photos;
            int i=0;
            while(i<photos.size()){
                String title=month(photos.get(i).date);
                int last=i+1;
                while(last<photos.size() && month(photos.get(last).date).equals(title))last++;
                rows.add(new Row(title,i,0));
                while(i<last){
                    int length=Math.min(columns,last-i);
                    rows.add(new Row(null,i,length));i+=length;
                }
            }
        }
        notifyDataSetChanged();
    }
    @Override public int getCount(){return rows.size();}
    @Override public Row getItem(int i){return rows.get(i);}
    @Override public long getItemId(int i){return i;}
    @Override public int getViewTypeCount(){return 3;}
    @Override public int getItemViewType(int i){return rows.get(i).title!=null?0:groups!=null?1:2;}
    @Override public boolean isEnabled(int i){return false;}
    @Override public boolean areAllItemsEnabled(){return false;}

    final class Tile extends LinearLayout {
        final ImageView image;
        final TextView title,count;
        final TextView play;
        Tile(boolean album){
            super(activity);setOrientation(VERTICAL);
            setClickable(true);setFocusable(true);
            FrameLayout picture=new FrameLayout(activity){
                @Override protected void onMeasure(int w,int h){
                    int side=MeasureSpec.getSize(w);
                    super.onMeasure(w,MeasureSpec.makeMeasureSpec(album?Math.round(.72f*side):side,MeasureSpec.EXACTLY));
                }
            };
            picture.setBackground(activity.shape(HAZE,12));picture.setClipToOutline(true);
            image=new ImageView(activity);picture.addView(image,new FrameLayout.LayoutParams(F,F));
            image.setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO);
            play=activity.text("▶",16,WHITE,true);play.setGravity(Gravity.CENTER);
            play.setBackground(activity.shape(0xaa17253e,21));
            picture.addView(play,new FrameLayout.LayoutParams(activity.dp(38),activity.dp(38),Gravity.CENTER));
            addView(picture,new LinearLayout.LayoutParams(F,W));
            if(album){
                setBackground(activity.shape(WHITE,16));int p=activity.dp(7);setPadding(p,p,p,p);
                title=activity.text("",15,INK,true);title.setSingleLine();title.setEllipsize(TextUtils.TruncateAt.END);
                count=activity.text("",12,MUTED,false);
                activity.add(this,title,F,W,7,0);activity.add(this,count,F,W,4,0);
            }else {title=null;count=null;}
            setForeground(new android.graphics.drawable.RippleDrawable(
                android.content.res.ColorStateList.valueOf(0x25356df3),null,activity.shape(WHITE,12)));
        }
        void bind(int position){
            Object model;
            long id;
            if(groups==null){
                Client.Photo photo=activity.photos.get(position);model=photo;id=photo.id;
                play.setVisibility(photo.video?VISIBLE:GONE);
                setContentDescription((photo.video?"播放视频 ":"查看照片 ")+photo.date+" "+photo.name);
                setOnClickListener(v->{if(!activity.busy)activity.openBrowser(position);});
            }else {
                Group group=groups.get(position);model=group;id=group.cover;
                title.setText("months".equals(activity.view)?month(group.name):group.name);
                count.setText(group.count+(group.automatic?" 张 · 含自动标记":"albums".equals(activity.view)?" 项":" 张照片"));
                play.setVisibility(GONE);
                setContentDescription(title.getText()+" "+count.getText());
                setOnClickListener(v->{if(!activity.busy)activity.drill(group.name,group.name);});
            }
            if(image.getTag()==model)return;
            image.setTag(model);
            image.setScaleType(ImageView.ScaleType.CENTER_INSIDE);
            image.setImageResource(R.drawable.icon);
            if(id>0)activity.requestCover(id,bitmap->{
                if(image.getTag()!=model||bitmap==null)return;
                image.setScaleType(ImageView.ScaleType.CENTER_CROP);image.setImageBitmap(bitmap);
            });
        }
    }
    @Override public View getView(int index,View old,ViewGroup parent){
        Row row=rows.get(index);
        if(row.title!=null){
            TextView header=old instanceof TextView?(TextView)old:activity.text("",15,INK,true);
            header.setText(row.title);
            header.setPadding(activity.dp(2),activity.dp(10),0,activity.dp(4));
            return header;
        }
        LinearLayout strip=old instanceof LinearLayout?(LinearLayout)old:activity.row(false);
        if(strip.getChildCount()!=columns){
            strip.removeAllViews();
            for(int i=0;i<columns;i++)activity.add(strip,new Tile(groups!=null),0,W,i==0?0:6,1);
        }
        for(int n=0;n<columns;n++){
            Tile tile=(Tile)strip.getChildAt(n);
            tile.setVisibility(n<row.length?View.VISIBLE:View.INVISIBLE);
            if(n<row.length)tile.bind(row.at+n);
        }
        return strip;
    }
}
