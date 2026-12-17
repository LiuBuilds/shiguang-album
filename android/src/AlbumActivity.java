package local.shiguang.album;

import android.Manifest;
import android.app.*;
import android.content.*;
import android.content.pm.PackageManager;
import android.graphics.*;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.*;
import android.text.InputType;
import android.util.LruCache;
import android.view.*;
import android.widget.*;
import java.util.*;
import java.util.concurrent.*;
import org.json.*;

public final class AlbumActivity extends Activity {
    static final int BLUE=0xff356df3,INK=0xff192841,MUTED=0xff5f708c,AIR=0xfff2f6ff,
        HAZE=0xffe4edff,GOOD=0xff146750,ERROR=0xffa23530,WHITE=Color.WHITE;
    static final int PICK=10,SAVE=11,CAMERA=12,PAGE=40;
    static final int F=-1,W=-2;
    final ExecutorService io=Executors.newSingleThreadExecutor();
    final ExecutorService largeImages=Executors.newSingleThreadExecutor();
    final ThreadPoolExecutor images=(ThreadPoolExecutor)Executors.newFixedThreadPool(3);
    final LruCache<Long,Bitmap> cache=new LruCache<Long,Bitmap>(14*1024*1024){
        protected int sizeOf(Long key,Bitmap bitmap){return bitmap.getAllocationByteCount();}
    };
    final ArrayList<Client.Photo> photos=new ArrayList<>();
    LinearLayout root,top;
    TextView status,hint,page;
    Button connect,type,disconnect,upload,prev,next,refresh,stop;
    FamilyVault vault;
    Button reconnect,forget;
    ProgressBar progress;
    ListView grid;
    LibraryGrid cards;
    volatile Client client;
    volatile int epoch;
    int offset,total;
    boolean busy;
    volatile boolean stopBatch;
    Client.Photo saving;
    Dialog cameraDialog;
    Browser browser;
    EditText search;
    Button filter;
    String applied="";
    boolean naturalSearch,possibleFace,automaticFace;

    int dp(int n){return Math.round(n*getResources().getDisplayMetrics().density);}
    GradientDrawable shape(int color,int radius){
        GradientDrawable g=new GradientDrawable();g.setColor(color);g.setCornerRadius(dp(radius));return g;
    }
    LinearLayout row(boolean vertical){
        LinearLayout v=new LinearLayout(this);
        v.setOrientation(vertical?LinearLayout.VERTICAL:LinearLayout.HORIZONTAL);
        v.setGravity(Gravity.CENTER_VERTICAL);
        return v;
    }
    void add(LinearLayout box,View v,int w,int h,int gap,float weight){
        LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(w<0?w:dp(w),h<0?h:dp(h),weight);
        if(box.getOrientation()==LinearLayout.VERTICAL)p.topMargin=dp(gap);else p.setMarginStart(dp(gap));
        box.addView(v,p);
    }
    TextView text(String value,int size,int color,boolean bold){
        TextView v=new TextView(this);v.setText(value);v.setTextColor(color);v.setTextSize(size);
        if(bold)v.setTypeface(Typeface.DEFAULT_BOLD);
        v.setIncludeFontPadding(false);v.setLineSpacing(dp(3),1);
        return v;
    }
    Button button(String name,boolean solid,Runnable task){
        Button b=new Button(this);b.setAllCaps(false);b.setText(name);b.setTextSize(14);
        b.setTextColor(solid?WHITE:BLUE);b.setGravity(Gravity.CENTER);b.setMinWidth(0);
        b.setPadding(dp(9),0,dp(9),0);b.setElevation(0);
        b.setBackground(new android.graphics.drawable.RippleDrawable(
            android.content.res.ColorStateList.valueOf(0x2500318c),shape(solid?BLUE:HAZE,13),null));
        b.setOnClickListener(v->task.run());return b;
    }
    void enable(View v,boolean on){v.setEnabled(on);v.setAlpha(on?1f:.48f);}
    void say(String msg,boolean error){
        hint.setOnClickListener(null);hint.setClickable(false);hint.setMaxLines(Integer.MAX_VALUE);
        hint.setEllipsize(null);
        hint.setVisibility(msg.isEmpty()?View.GONE:View.VISIBLE);
        hint.setTextColor(error?ERROR:MUTED);hint.setText(msg);
    }
    void notice(String msg){Toast.makeText(this,msg,Toast.LENGTH_LONG).show();}
    void pairView(){
        root.removeAllViews();
        ScrollView scroll=new ScrollView(this);scroll.setFillViewport(true);
        add(root,scroll,F,F,0,1);
        LinearLayout wrap=row(true);wrap.setGravity(Gravity.CENTER_VERTICAL);
        scroll.addView(wrap,new ScrollView.LayoutParams(F,W));
        ImageView mark=new ImageView(this);mark.setImageResource(R.drawable.icon);
        add(wrap,mark,68,68,18,0);
        add(wrap,text("拾光相册",30,INK,true),F,W,18,0);
        add(wrap,text("手机与家里的电脑，共享你的照片。",15,MUTED,false),F,W,7,0);
        LinearLayout box=row(true);box.setBackground(shape(WHITE,22));box.setPadding(dp(20),dp(20),dp(20),dp(20));
        add(wrap,box,F,W,28,0);
        add(box,text("连接电脑",21,INK,true),F,W,0,0);
        add(box,text("家庭空间可通过已配置的私人 VPN 在外备份。临时访问电脑图库时，请连接同一 Wi-Fi。",15,MUTED,false),F,W,10,0);
        reconnect=button("重连家庭空间",true,()->pair(null));
        forget=button("忘记配对",false,this::askForget);
        if(vault.saved()){
            LinearLayout saved=row(false);add(box,saved,F,50,18,0);
            add(saved,reconnect,0,48,0,1);add(saved,forget,W,48,7,0);
        }
        connect=button("扫描配对二维码",true,this::camera);
        type=button("粘贴配对码",false,this::manual);
        add(box,connect,F,50,22,0);add(box,type,F,48,10,0);
        hint=text("",13,MUTED,false);add(box,hint,F,W,14,0);
        say("只扫描自己信任的二维码。请勿分享配对码。",false);
        add(wrap,text("只备份你选择的照片，手机原片保留。",13,MUTED,false),F,W,18,0);
        busy=false;
    }
    @Override public void onCreate(Bundle state){
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        root=row(true);root.setBackgroundColor(AIR);
        root.setPadding(dp(18),dp(12),dp(18),dp(10));
        if(Build.VERSION.SDK_INT>=30){
            getWindow().setDecorFitsSystemWindows(false);
            root.setOnApplyWindowInsetsListener((v,w)->{
                Insets i=w.getInsets(WindowInsets.Type.systemBars()|WindowInsets.Type.displayCutout()|WindowInsets.Type.ime());
                v.setPadding(dp(13)+i.left,dp(7)+i.top,dp(13)+i.right,dp(6)+i.bottom);return w;
            });
        }
        vault=new FamilyVault(this);
        setContentView(root);pairView();
    }
    @Override protected void onResume(){super.onResume();foreground=true;}
    @Override protected void onPause(){
        foreground=false;
        if(cameraDialog!=null)cameraDialog.dismiss();
        if(browser!=null&&browser.movie!=null)browser.movie.pause();
        super.onPause();
    }
    @Override protected void onDestroy(){
        epoch++;
        if(client!=null){client.close();client=null;}
        if(browser!=null)browser.dismiss();
        io.shutdownNow();images.shutdownNow();largeImages.shutdownNow();cache.evictAll();super.onDestroy();
    }
    void manual(){
        EditText edit=new EditText(this);edit.setSingleLine(true);edit.setHint("FAM1|… 或 FA1|…");
        edit.setSaveEnabled(false);
        edit.setImeOptions(android.view.inputmethod.EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING);
        edit.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_VARIATION_PASSWORD);
        edit.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
        AlertDialog d=new AlertDialog.Builder(this).setTitle("粘贴配对码").setView(edit)
            .setNegativeButton("取消",null).setPositiveButton("连接",(x,i)->pair(edit.getText().toString())).create();
        d.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);d.show();
    }
    void camera(){
        if(checkSelfPermission(Manifest.permission.CAMERA)!=PackageManager.PERMISSION_GRANTED){
            requestPermissions(new String[]{Manifest.permission.CAMERA},CAMERA);return;
        }
        Dialog d=new Dialog(this,android.R.style.Theme_Material_NoActionBar);
        cameraDialog=d;
        LinearLayout pane=row(true);pane.setPadding(dp(14),dp(45),dp(14),dp(42));
        add(pane,text("将二维码放在画面中央",19,WHITE,true),F,W,0,0);
        Scanner scanner=new Scanner(this,value->{
            if(!d.isShowing())return;
            d.dismiss();
            if(value==null)say("无法打开相机，请粘贴配对码",true);
            else pair(value);
        });
        add(pane,scanner,F,0,18,1);add(pane,button("取消",false,d::dismiss),F,46,16,0);
        d.setContentView(pane);d.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        d.setOnDismissListener(x->{scanner.stop();cameraDialog=null;});d.show();
    }
    @Override public void onRequestPermissionsResult(int request,String[] perms,int[] grants){
        super.onRequestPermissionsResult(request,perms,grants);
        if(request==CAMERA && grants.length>0 && grants[0]==PackageManager.PERMISSION_GRANTED)camera();
        else say("相机权限未开启，可以粘贴配对码。",false);
    }
    void pairing(boolean inProgress){
        busy=inProgress;
        for(Button button:new Button[]{connect,type,reconnect,forget})enable(button,!busy);
    }
    void askForget(){
        if(busy)return;
        new AlertDialog.Builder(this).setTitle("忘记此手机上的家庭空间？")
            .setMessage("只清除本机保存的配对，不删除电脑或手机中的照片。以后需要重新扫码连接。")
            .setNegativeButton("取消",null).setPositiveButton("忘记配对",(d,i)->{
                pairing(true);
                io.execute(()->{
                    try{
                        vault.forget();
                        runOnUiThread(()->{if(!isDestroyed()){pairView();say("已清除家庭空间配对。",false);}});
                    }catch(Exception ex){
                        runOnUiThread(()->{pairing(false);say("清除失败，请在电脑端撤销配对。",true);});
                    }
                });
            }).show();
    }
    void remember(Client c){
        if(!c.peer.family)return;
        String detail=vault.saved()?"会替换这台手机上之前记住的账号。":"下次可点「重连家庭空间」再次访问。";
        new AlertDialog.Builder(this).setTitle("记住家庭空间？")
            .setMessage(detail+"配对凭据由手机密钥库加密保护。请只在个人手机上使用，断开后可选择忘记。")
            .setNegativeButton("本次连接",null)
            .setPositiveButton("记住",(d,i)->io.execute(()->{
                try{
                    vault.save(c.peer);
                    runOnUiThread(()->{if(!isDestroyed()){
                        if(client==null&&!busy)pairView();
                        notice("已加密记住家庭空间");
                    }});
                }catch(Exception ex){runOnUiThread(()->notice("未能安全保存，当前连接仍可使用"));}
            })).show();
    }
    void pair(String payload){
        if(busy)return;
        pairing(true);say("正在验证电脑证书…",false);
        int mark=++epoch;
        io.execute(()->{
            try{
                Peer peer;
                if(payload!=null)peer=new Peer(payload);
                else {
                    try{peer=vault.read();}
                    catch(Exception ex){throw new Client.Failure("无法读取本机配对，请忘记配对并重新扫码。");}
                }
                Client c=new Client(this,peer);
                JSONObject response=c.get("/v1/status");
                if(response.optInt("version")!=1)throw new Client.Failure("请更新电脑端连接程序");
                runOnUiThread(()->{
                    if(mark!=epoch){c.close();return;}
                    naturalSearch=!peer.family&&response.optInt("naturalSearch")==1;
                    client=c;busy=false;library(response.optJSONArray("views"));
                    if(payload!=null&&peer.family)remember(c);
                });
            }catch(Exception ex){
                runOnUiThread(()->{if(mark==epoch){
                    pairing(false);say(Client.problem(ex),true);
                }});
            }
        });
    }

    final LinkedHashMap<String,String> tabs=new LinkedHashMap<>();
    final Map<String,Button> tabButtons=new HashMap<>();
    final Deque<String> transfers=new ArrayDeque<>();
    Button tasks,back,months;
    FrameLayout content;
    LinearLayout query,bottom,header;
    HorizontalScrollView tabScroll;
    List<LibraryGrid.Group> lastGroups;
    PhotoMapView lastMap;
    String view="all",group="",groupLabel="";
    int indexPosition;
    boolean hasMonths,foreground;
    TextView counter;

    void library(JSONArray views){
        boolean family=client.peer.family;
        Set<String> supported=new HashSet<>();
        if(views!=null)for(int i=0;i<views.length();i++){
            String key=views.optString(i,"");
            if(client.peer.permits(key))supported.add(key);
        }
        hasMonths=supported.contains("months");
        tabs.clear();tabButtons.clear();
        tabs.put("all","时间轴");
        for(String[] tab:new String[][]{{"smart","智能相册"},{"people","人物"},{"map","地图"},{"videos","视频"},{"albums","我的相册"}})
            if(supported.contains(tab[0]))tabs.put(tab[0],tab[1]);

        root.removeAllViews();top=row(false);add(root,top,F,44,0,0);
        ImageView logo=new ImageView(this);logo.setImageResource(R.drawable.icon);add(top,logo,27,27,0,0);
        status=text(family?"家庭空间":"拾光相册",18,INK,true);
        status.setSingleLine();status.setEllipsize(android.text.TextUtils.TruncateAt.END);
        add(top,status,0,W,7,1);
        upload=button("备份",true,this::pick);add(top,upload,W,38,5,0);
        tasks=button("任务",false,()->switchView("tasks"));add(top,tasks,W,38,5,0);
        disconnect=button("断开",false,this::leave);add(top,disconnect,W,38,5,0);
        LinearLayout nav=row(false);add(root,nav,F,43,5,0);
        tabScroll=new HorizontalScrollView(this);tabScroll.setHorizontalScrollBarEnabled(false);
        LinearLayout items=row(false);tabScroll.addView(items);
        add(nav,tabScroll,0,43,0,1);
        for(Map.Entry<String,String> entry:tabs.entrySet()){
            String key=entry.getKey();
            Button chip=button(entry.getValue(),false,()->switchView(key));
            tabButtons.put(key,chip);add(items,chip,W,39,items.getChildCount()==0?0:4,0);
        }
        if(tabs.size()>1){
            Button more=button("全部 ▾",false,()->{});
            add(nav,more,W,39,4,0);
            more.setOnClickListener(v->{
                PopupMenu menu=new PopupMenu(this,v);
                for(Map.Entry<String,String> tab:tabs.entrySet())
                    menu.getMenu().add(tab.getValue()).setOnMenuItemClickListener(item->{switchView(tab.getKey());return true;});
                menu.getMenu().add("任务").setOnMenuItemClickListener(item->{switchView("tasks");return true;});
                menu.show();
            });
        }
        query=row(false);add(root,query,F,43,9,0);
        search=new EditText(this);search.setSingleLine();
        search.setTextSize(14);search.setTextColor(INK);search.setHintTextColor(MUTED);
        search.setBackground(shape(WHITE,12));search.setPadding(dp(12),0,dp(8),0);
        search.setFilters(new android.text.InputFilter[]{new android.text.InputFilter.LengthFilter(60)});
        search.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        search.setImeOptions(android.view.inputmethod.EditorInfo.IME_ACTION_SEARCH);
        search.setOnEditorActionListener((v,action,event)->{applyFilter();return true;});
        filter=button("搜索",true,this::applyFilter);
        add(query,search,0,43,0,1);add(query,filter,W,43,8,0);
        header=row(false);add(root,header,F,43,5,0);
        back=button("‹ 返回",false,this::up);add(header,back,W,36,0,0);
        page=text("",16,INK,true);page.setSingleLine();page.setEllipsize(android.text.TextUtils.TruncateAt.END);
        add(header,page,0,W,5,1);
        months=button("按月",false,()->switchView("months"));add(header,months,W,36,4,0);
        refresh=button("刷新",false,this::reload);add(header,refresh,W,36,4,0);
        stop=button("停止",false,()->{stopBatch=true;enable(stop,false);say("当前照片传完后停止…",false);});
        add(header,stop,W,36,4,0);stop.setVisibility(View.GONE);
        hint=text("",13,MUTED,false);add(root,hint,F,W,4,0);
        progress=new ProgressBar(this,null,android.R.attr.progressBarStyleHorizontal);
        progress.setMax(100);add(root,progress,F,7,3,0);
        content=new FrameLayout(this);add(root,content,F,0,5,1);
        grid=new ListView(this);grid.setDivider(null);grid.setDividerHeight(dp(6));
        grid.setItemsCanFocus(true);grid.setVerticalScrollBarEnabled(false);
        cards=new LibraryGrid(this);grid.setAdapter(cards);
        grid.addOnLayoutChangeListener((v,l,t,r,b,ol,ot,oright,ob)->{
            if(r-l!=oright-ol)grid.post(()->{if(client!=null && grid==v)cards.resize(v.getWidth());});
        });
        bottom=row(false);add(root,bottom,F,44,6,0);
        prev=button("上一页",false,()->load(offset-PAGE));next=button("下一页",false,()->load(offset+PAGE));
        counter=text("",13,MUTED,true);counter.setGravity(Gravity.CENTER);
        add(bottom,prev,0,42,0,1);add(bottom,counter,0,W,5,1.15f);add(bottom,next,0,42,5,1);
        job(false);switchView("all");
    }
    void body(View v){
        if(content.getChildCount()==1 && content.getChildAt(0)==v)return;
        content.removeAllViews();
        if(v!=null)content.addView(v,new FrameLayout.LayoutParams(F,F));
    }
    boolean isTasks(){return "tasks".equals(view);}
    boolean isIndex(){return !isTasks() && !"all".equals(view) && !"videos".equals(view) && group.isEmpty();}
    String title(){
        if(isTasks())return "传输任务";
        if(!group.isEmpty())return "months".equals(view)?LibraryGrid.month(group):groupLabel;
        if("months".equals(view))return "按月查看";
        if("all".equals(view))return client.peer.family?"我的备份":"电脑图库";
        return tabs.get(view);
    }
    void heading(){
        for(Map.Entry<String,Button> entry:tabButtons.entrySet()){
            Button chip=entry.getValue();
            boolean selected=entry.getKey().equals("months".equals(view)?"all":view);
            chip.setTextColor(selected?WHITE:MUTED);
            chip.setBackground(shape(selected?BLUE:WHITE,13));
            if(selected)chip.post(()->tabScroll.smoothScrollTo(Math.max(0,chip.getLeft()-dp(14)),0));
        }
        tasks.setBackground(shape(isTasks()?BLUE:HAZE,13));tasks.setTextColor(isTasks()?WHITE:BLUE);
        boolean media=!isIndex()&&!isTasks();
        query.setVisibility(media?View.VISIBLE:View.GONE);
        search.setHint(client.peer.family||"videos".equals(view)?"按日期，如 2024 或 2024-05":
            naturalSearch?"如 晓星在2023年在深圳吃饭":"姓名和日期，如 晓星 2024");
        months.setVisibility(hasMonths&&"all".equals(view)?View.VISIBLE:View.GONE);
        back.setVisibility(!group.isEmpty()||"months".equals(view)||isTasks()?View.VISIBLE:View.GONE);
        refresh.setVisibility(isTasks()?View.GONE:View.VISIBLE);
        refresh.setText("刷新");page.setText(title());bottom.setVisibility(View.GONE);
        say("",false);
        possibleFace=automaticFace=false;
    }
    void resetGrid(){
        photos.clear();offset=0;total=0;applied="";search.setText("");
        cards.show(null);body(null);heading();
    }
    void switchView(String key){
        if(busy||client==null)return;
        hideInput();
        view=key;group="";groupLabel="";indexPosition=0;lastGroups=null;lastMap=null;
        resetGrid();
        if(isTasks())showTasks();
        else if(isIndex())loadIndex();
        else load(0);
    }
    void reload(){
        if(busy)return;
        cache.evictAll();
        if(isIndex()){switchView(view);return;}
        search.setText("");applyFilter();
    }
    void drill(String key,String label){
        if(busy||key.isEmpty())return;
        indexPosition=grid.getFirstVisiblePosition();
        group=key;groupLabel=label;resetGrid();load(0);
    }
    void up(){
        if(busy)return;
        if(!group.isEmpty()){
            hideInput();group="";groupLabel="";resetGrid();displayIndex();
        }else switchView("all");
    }
    @Override public void onBackPressed(){
        if(client==null){super.onBackPressed();return;}
        if(busy){leave();return;}
        if(!group.isEmpty()||!"all".equals(view))up();
        else leave();
    }
    void loadIndex(){
        Client c=client;String key=view;
        job(true);say("正在读取"+title()+"…",false);progress.setIndeterminate(true);
        io.execute(()->{
            try{
                JSONArray data=c.get(c.peer.groupPath(key)).getJSONArray("items");
                ArrayList<LibraryGrid.Group> results=new ArrayList<>();
                if(!key.equals("map"))
                    for(int i=0;i<data.length();i++)results.add(new LibraryGrid.Group(data.getJSONObject(i)));
                runOnUiThread(()->{
                    if(client!=c||!key.equals(view))return;
                    job(false);
                    if(key.equals("map")){
                        lastMap=new PhotoMapView(this,data,id->drill(id,"此处的照片"));
                        lastMap.setCoverLoader(this::requestCover);
                    }else lastGroups=results;
                    displayIndex();
                });
            }catch(Exception e){fail(c,e);}
        });
    }
    void displayIndex(){
        hint.setVisibility(View.GONE);
        if(lastMap!=null){body(lastMap);return;}
        if(lastGroups==null){loadIndex();return;}
        page.setText(title()+"   ·   "+lastGroups.size());
        cards.show(lastGroups);body(grid);
        grid.setSelection(Math.max(0,indexPosition));
        if(lastGroups.isEmpty()){
            String empty="people".equals(view)?"还没有人物。请先在电脑相册中标记姓名。":
                "albums".equals(view)?"还没有相册。请在电脑上选中照片并加入相册。":"暂无可用的照片。";
            say(empty,false);
        }
    }
    void requestCover(long id,java.util.function.Consumer<Bitmap> ready){
        Client c=client;
        if(c==null||id<=0){ready.accept(null);return;}
        Bitmap old=cache.get(id);
        if(old!=null){ready.accept(old);return;}
        images.execute(()->{
            if(c.closed)return;
            Bitmap value=cache.get(id);
            try{if(value==null)value=c.thumbnail(id);}catch(Exception ignored){}
            Bitmap image=value;
            runOnUiThread(()->{
                if(client!=c||c.closed)return;
                if(image!=null)cache.put(id,image);
                ready.accept(image);
            });
        });
    }
    void showTasks(){
        ScrollView list=new ScrollView(this);body(list);
        LinearLayout inner=row(true);list.addView(inner,new ScrollView.LayoutParams(F,W));
        LinearLayout panel=row(true);panel.setBackground(shape(WHITE,18));panel.setPadding(dp(14),dp(15),dp(14),dp(15));
        add(inner,panel,F,W,0,0);
        add(panel,text(client.peer.family?"家庭空间  ·  独立备份":"个人图库  ·  已连接电脑",16,GOOD,true),F,W,0,0);
        add(panel,text(client.peer.family?"照片直接保存到你的账号目录。":"照片保存在电脑的「PhoneBackup」。扫描备份目录后可在图库中查看。",14,MUTED,false),F,W,8,0);
        if(!busy)add(panel,button("选照片备份",true,this::pick),F,45,14,0);
        add(inner,text("本次连接的任务",16,INK,true),F,W,18,0);
        if(transfers.isEmpty())add(inner,text(busy?"传输完成后会在这里显示结果。":"还没有备份或下载任务。",14,MUTED,false),F,W,9,0);
        for(String record:transfers){
            TextView item=text(record,14,INK,false);item.setBackground(shape(WHITE,13));
            item.setPadding(dp(13),dp(12),dp(13),dp(12));add(inner,item,F,W,8,0);
        }
    }
    void record(String task,String summary){
        String time=new java.text.SimpleDateFormat("HH:mm",Locale.CHINA).format(new Date());
        transfers.addFirst(time+"    "+task+"\n"+summary);
        if(transfers.size()>30)transfers.removeLast();
        if(isTasks())showTasks();
    }
    void leave(){
        if(busy){
            new AlertDialog.Builder(this).setTitle("停止传输并断开？")
                .setMessage("已经传完的照片会保留。")
                .setPositiveButton("断开",(d,i)->end()).setNegativeButton("取消",null).show();
        }else end();
    }
    void end(){
        epoch++; stopBatch=true;client.close();client=null;photos.clear();
        cache.evictAll();images.getQueue().clear();saving=null;
        lastGroups=null;lastMap=null;transfers.clear();tabButtons.clear();
        cards.show(null);body(null);
        offset=0;total=0;applied="";getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        pairView();
    }
    void job(boolean running){
        busy=running;enable(upload,!busy);enable(refresh,!busy);
        enable(filter,!busy);enable(search,!busy);enable(months,!busy);enable(back,!busy);
        enable(tasks,!busy);
        enable(prev,!busy&&offset>0);enable(next,!busy&&offset+PAGE<total);
        progress.setVisibility(busy?View.VISIBLE:View.GONE);progress.setProgress(0);
        stop.setVisibility(View.GONE);
        if(busy)getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        else getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
    }
    void applyFilter(){
        if(busy)return;
        String term=search.getText().toString().trim();
        if(client.peer.family&&!term.isEmpty()&&!term.matches("[0-9年月日号 ./-]+")){
            say("家庭空间仅按日期筛选，例如 2024-05。",true);return;
        }
        hideInput();load(0,term,0);
    }
    void hideInput(){
        android.view.inputmethod.InputMethodManager keyboard=
            (android.view.inputmethod.InputMethodManager)getSystemService(INPUT_METHOD_SERVICE);
        keyboard.hideSoftInputFromWindow(search.getWindowToken(),0);
        search.clearFocus();
    }
    void load(int start){load(start,applied,0);}
    void load(int start,String term,int browse){
        if(busy||client==null||start<0)return;
        String scope=view,key=group;
        boolean semantic=naturalSearch&&!term.isEmpty()&&!"videos".equals(scope);
        Client c=client;job(true);say(semantic?"电脑正在本地检索，首次加载可能需要一点时间…":"正在读取…",false);
        progress.setIndeterminate(true);
        io.execute(()->{
            try {
                JSONObject json=c.get(c.peer.pagePath(start,PAGE,term,scope,key));
                ArrayList<Client.Photo> results=new ArrayList<>();
                JSONArray list=json.getJSONArray("items");int count=json.getInt("total");
                for(int i=0;i<list.length()&&i<PAGE;i++)results.add(new Client.Photo(list.getJSONObject(i)));
                runOnUiThread(()->{
                    if(client!=c)return;
                    photos.clear();photos.addAll(results);offset=start;total=count;
                    applied=term;search.setText(term);search.setSelection(term.length());
                    cards.show(null);body(grid);
                    String suffix="videos".equals(view)||"albums".equals(view)?" 项":" 张";
                    possibleFace=semantic&&json.optBoolean("inferred",false);
                    automaticFace=naturalSearch&&json.optBoolean("automatic",false);
                    page.setText((term.isEmpty()?title():possibleFace?"人脸候选 · 需核对":"搜索结果")+"  ·  "+total+suffix);
                    refresh.setText(term.isEmpty()?"刷新":"清除筛选");
                    String empty=c.peer.family?"此账号还没有照片，点「备份」开始。":
                        "videos".equals(view)?"电脑端尚未收录视频。":"当前范围内没有照片。";
                    String missing=c.peer.family?"此日期没有已备份的照片。":"没有匹配的内容，请核对当前范围和日期。";
                    String explanation=semantic?json.optString("note",""):"";
                    if(automaticFace)explanation="含自动标记，可能有误。 "+explanation;
                    if(possibleFace)explanation="相似人脸仅供参考，请自行核对。 "+explanation;
                    if(!explanation.isEmpty())searchNote(explanation);
                    else say(total==0?(term.isEmpty()?empty:missing):"",false);
                    bottom.setVisibility(total>PAGE||offset>0?View.VISIBLE:View.GONE);
                    counter.setText((1+offset/PAGE)+" / "+Math.max(1,(total+PAGE-1)/PAGE));
                    job(false);
                    if(browse!=0&&!photos.isEmpty()&&!isFinishing()&&!isDestroyed())
                        openBrowser(browse<0?photos.size()-1:0);
                });
            }catch(Exception e){fail(c,e);}
        });
    }
    void searchNote(String detail){
        say(detail,possibleFace||automaticFace);
        hint.setMaxLines(3);hint.setEllipsize(android.text.TextUtils.TruncateAt.END);
        hint.setOnClickListener(v->{
            AlertDialog dlg=new AlertDialog.Builder(this).setTitle(possibleFace?"相似人脸候选 · 需要核对":"搜索说明")
                .setMessage(detail).setPositiveButton("知道了",null).create();
            dlg.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);dlg.show();
        });
    }
    void fail(Client c,Exception e){runOnUiThread(()->{if(client==c){job(false);say(Client.problem(e),true);}});}

    void pick(){
        Intent i=new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
            .setType("image/*").putExtra(Intent.EXTRA_ALLOW_MULTIPLE,true).putExtra(Intent.EXTRA_LOCAL_ONLY,true);
        try{startActivityForResult(i,PICK);}catch(ActivityNotFoundException ex){notice("没有可用的系统文件选择器");}
    }

    void openBrowser(int position){
        if(browser!=null||position<0||position>=photos.size())return;
        browser=new Browser();
        browser.show();
        browser.display(position);
    }

    final class Browser extends Dialog {
        final ImageView image;
        final TextView count,note,caption;
        final FrameLayout media;
        MoviePanel movie;
        final Button previous,following,save;
        Future<?> pending;
        int position,serial;
        float startX,startY;
        Browser(){
            super(AlbumActivity.this,android.R.style.Theme_Material_NoActionBar);
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
            LinearLayout layout=row(true);layout.setBackgroundColor(0xff111824);
            layout.setPadding(dp(14),dp(42),dp(14),dp(52));
            if(Build.VERSION.SDK_INT>=30){
                getWindow().setDecorFitsSystemWindows(false);
                layout.setOnApplyWindowInsetsListener((v,w)->{
                    Insets i=w.getInsets(WindowInsets.Type.systemBars()|WindowInsets.Type.displayCutout());
                    v.setPadding(dp(14)+i.left,dp(10)+i.top,dp(14)+i.right,dp(12)+i.bottom);return w;
                });
            }
            LinearLayout heading=row(false);add(layout,heading,F,44,0,0);
            count=text("",16,WHITE,true);count.setSingleLine();add(heading,count,0,W,0,1);
            add(heading,button("关闭",false,this::dismiss),W,40,8,0);
            image=new ImageView(AlbumActivity.this);image.setScaleType(ImageView.ScaleType.FIT_CENTER);
            media=new FrameLayout(AlbumActivity.this);
            media.addView(image,new FrameLayout.LayoutParams(F,F));
            add(layout,media,F,0,8,1);
            image.setOnTouchListener((v,e)->{
                if(e.getActionMasked()==MotionEvent.ACTION_DOWN){
                    startX=e.getX();startY=e.getY();
                }else if(e.getActionMasked()==MotionEvent.ACTION_UP){
                    float dx=e.getX()-startX, dy=e.getY()-startY;
                    if(Math.abs(dx)>dp(55)&&Math.abs(dx)>Math.abs(dy)*1.4f)move(dx<0?1:-1);
                }
                return true;
            });
            caption=text("",15,WHITE,true);caption.setSingleLine();caption.setEllipsize(android.text.TextUtils.TruncateAt.MIDDLE);
            add(layout,caption,F,W,10,0);
            note=text("",13,0xffc2d6f3,false);add(layout,note,F,W,6,0);
            LinearLayout controls=row(false);add(layout,controls,F,48,16,0);
            previous=button("上一项",false,()->move(-1));following=button("下一项",false,()->move(1));
            add(controls,previous,0,46,0,1);
            save=button("保存原图",true,()->{
                Client.Photo picked=photos.get(position);
                if(!picked.video){dismiss();chooseDownload(picked);}
            });
            add(controls,save,0,46,7,1.3f);
            add(controls,following,0,46,7,1);
            setContentView(layout);
            setOnDismissListener(d->{
                serial++;
                if(movie!=null){movie.close();movie=null;}
                if(pending!=null)pending.cancel(true);
                image.setImageDrawable(null);
                if(browser==this)browser=null;
            });
        }
        void move(int step){
            int nextPosition=position+step;
            if(nextPosition+offset<0||nextPosition+offset>=total)return;
            if(nextPosition>=0 && nextPosition<photos.size()){display(nextPosition);return;}
            int start=offset+step*PAGE;
            dismiss();load(start,applied,step);
        }
        boolean current(int task){return isShowing() && task==serial && browser==this;}
        void display(int index){
            position=index;
            if(pending!=null)pending.cancel(true);
            final int task=++serial;
            Client.Photo item=photos.get(index);
            Client c=client;
            count.setText((possibleFace?"人脸候选 · 需核对   ":automaticFace?"含自动标记   ":"")+(index+offset+1)+" / "+total+"     "+item.date);
            caption.setText(item.name);image.setContentDescription(item.name);
            enable(previous,index+offset>0);enable(following,index+offset+1<total);
            if(movie!=null){movie.close();media.removeView(movie);movie=null;}
            save.setVisibility(item.video?View.GONE:View.VISIBLE);
            image.setVisibility(item.video?View.GONE:View.VISIBLE);
            if(item.video){
                image.setImageDrawable(null);
                movie=new MoviePanel(AlbumActivity.this,item,note);
                media.addView(movie,new FrameLayout.LayoutParams(F,F));
                return;
            }
            image.setImageBitmap(cache.get(item.id));
            note.setText("正在从电脑读取大图…");
            pending=largeImages.submit(()->{
                try{
                    Bitmap bitmap=c.preview(item,pct->runOnUiThread(()->{
                        if(current(task))note.setText("正在读取大图  "+pct+"%");
                    }));
                    runOnUiThread(()->{
                        if(!current(task)){bitmap.recycle();return;}
                        image.setImageBitmap(bitmap);
                        note.setText(android.text.format.Formatter.formatFileSize(AlbumActivity.this,item.size)
                             +"    ·    左右滑动切换照片");
                    });
                }catch(Exception e){
                    runOnUiThread(()->{if(current(task))note.setText(Client.problem(e));});
                }
            });
        }
    }
    void chooseDownload(Client.Photo p){
        AlertDialog.Builder d=new AlertDialog.Builder(this).setTitle("下载原图")
            .setMessage(p.name+"\n"+p.date+"    ·    "+android.text.format.Formatter.formatFileSize(this,p.size));
        Bitmap thumbnail=cache.get(p.id);
        if(thumbnail!=null){
            ImageView photo=new ImageView(this);photo.setImageBitmap(thumbnail);
            photo.setAdjustViewBounds(true);photo.setMaxHeight(dp(280));d.setView(photo);
        }
        d.setNegativeButton("取消",null).setPositiveButton("保存到手机",(dlg,j)->{
            if(Build.VERSION.SDK_INT>=29)download(p,null);
            else {
                saving=p;
                Intent create=new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                    .setType(p.mime).putExtra(Intent.EXTRA_TITLE,p.name).putExtra(Intent.EXTRA_LOCAL_ONLY,true);
                try{startActivityForResult(create,SAVE);}catch(ActivityNotFoundException ex){notice("无法打开保存窗口");}
            }
        }).show();
    }
    void download(Client.Photo p,Uri dest){
        Client c=client;job(true);progress.setIndeterminate(false);say("正在下载原图…",false);
        io.execute(()->{
            try {
                c.download(p,dest,n->runOnUiThread(()->{if(client==c){progress.setProgress(n);say("下载原图  "+n+"%",false);}}));
                runOnUiThread(()->{if(client==c){
                    job(false);String result=dest==null?"已保存到手机相册「拾光相册」。":"已保存到所选位置。";
                    say(result,false);record("下载原图",result);
                }});
            }catch(Exception e){
                runOnUiThread(()->{if(client==c){job(false);say(Client.problem(e),true);record("下载失败",Client.problem(e));}});
            }
        });
    }
    @Override protected void onActivityResult(int request,int result,Intent response){
        super.onActivityResult(request,result,response);
        if(result!=RESULT_OK||response==null||client==null||busy)return;
        if(request==SAVE && saving!=null && response.getData()!=null){
            download(saving,response.getData());saving=null;
        }else if(request==PICK){
            LinkedHashSet<Uri> uris=new LinkedHashSet<>();
            if(response.getData()!=null)uris.add(response.getData());
            ClipData clip=response.getClipData();
            if(clip!=null)for(int i=0;i<clip.getItemCount();i++){
                Uri uri=clip.getItemAt(i).getUri();if(uri!=null)uris.add(uri);
            }
            if(!uris.isEmpty())new AlertDialog.Builder(this).setTitle("备份 "+uris.size()+" 张照片？")
                .setMessage((client.peer.family?"将传到本账号的家庭空间，外出时可能消耗移动流量。":"仅发送到当前配对的电脑。")+
                    "相同内容不会重复保存。单张限 64 MiB、5000 万像素。传输时请保持此页面打开。")
                .setPositiveButton("开始备份",(d,i)->backup(uris)).setNegativeButton("取消",null).show();
        }
    }
    void backup(Set<Uri> uris){
        if(client==null||busy)return;
        if(!isTasks())switchView("tasks");
        Client c=client;job(true);showTasks();progress.setIndeterminate(false);stopBatch=false;
        stop.setVisibility(View.VISIBLE);enable(stop,true);say("正在准备照片…",false);
        io.execute(()->{
            int copied=0,duplicate=0,errors=0,count=0;
            String reason="";
            for(Uri uri:uris){
                if(c.closed||stopBatch)break;
                final int index=count++;
                runOnUiThread(()->{if(client==c&&!stopBatch)say("正在备份  "+(index+1)+" / "+uris.size(),false);});
                try{
                    if(c.backup(uri,pct->runOnUiThread(()->{if(client==c)progress.setProgress(
                        (int)((index*100L+pct)/uris.size()));})))duplicate++;else copied++;
                }catch(Exception ex){
                    errors++;reason=Client.problem(ex);
                    if(ex instanceof javax.net.ssl.SSLException || ex instanceof java.net.SocketException ||
                       ex instanceof java.net.SocketTimeoutException || reason.contains("配对已失效") ||
                       reason.contains("空间不足") || reason.contains("Wi-Fi"))break;
                }
            }
            final boolean failed=errors>0;
            final String msg=(count<uris.size()?"已停止，未处理 "+(uris.size()-count)+" 张。":"")+
                "新增 "+copied+" 张，重复 "+duplicate+" 张，失败 "+errors+" 张。"+
                (failed?"\n"+reason:(c.peer.family?"刷新即可浏览本账号备份。":"电脑扫描备份目录后，刷新即可浏览。"));
            runOnUiThread(()->{if(client==c){
                job(false);say("",false);record("备份 "+uris.size()+" 张",msg);
            }});
        });
    }
}
