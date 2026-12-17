package local.shiguang.album;
import com.google.zxing.*;
import com.google.zxing.qrcode.*;
import com.google.zxing.common.*;
import javax.net.ssl.HttpsURLConnection;

public final class ProtocolCheck {
    static String data(String host){
        return "FA1|"+host+"|48629|"+"a".repeat(64)+"|"+"b".repeat(64);
    }
    public static void main(String[] args)throws Exception{
        if(!Peer.listPath(40,40,"  ").equals("/v1/photos?offset=40&limit=40"))throw new AssertionError("empty query");
        String query=Peer.listPath(0,40," 妈妈 2024+05&爸爸 ");
        if(!query.startsWith("/v1/photos?offset=0&limit=40&q=%E5%A6%88%E5%A6%88%202024%2B05%26"))
            throw new AssertionError("query escaping");
        if(!java.net.URLDecoder.decode(query.substring(query.indexOf("&q=")+3),"UTF-8").equals("妈妈 2024+05&爸爸"))
            throw new AssertionError("query decoding");
        System.out.println("Search path, trimmed filters and UTF-8 encoding OK");
        for (String host:new String[]{"10.0.0.1","172.16.0.6","172.31.255.5","192.168.1.5"}) {
            Peer p=new Peer(data(host));
            HttpsURLConnection c=(HttpsURLConnection)p.url("/v1/status").openConnection();
            p.secure(c);
            if (!c.getURL().toString().equals("https://"+host+":48629/v1/status") || c.getInstanceFollowRedirects())throw new AssertionError();
            c.disconnect();
        }
        for (String bad:new String[]{"localhost","foo","127.0.0.1","1.2.3.4","169.254.169.254","172.32.0.1","192.168.0.300","10.0.0.2@example.org","10.0.0.1\n","10.0.0.01"}) {
            try{new Peer(data(bad));throw new AssertionError(bad);}catch(IllegalArgumentException good){}
        }
        String qr=data("192.168.1.5");
        Peer owner=new Peer(qr);
        Peer member=new Peer(qr.replace("FA1","FAM1").replace("48629","48630"));
        for(Peer peer:new Peer[]{owner,member}){
            String term=peer.family?"2023":"晓星在2023年在深圳吃饭的照片";
            String path=peer.pagePath(0,40,term,"all","");
            if(!java.net.URLDecoder.decode(path.split("&q=")[1],"UTF-8").equals(term))throw new AssertionError("whole query");
            for(String route:new String[]{"/v1/status",path,"/v1/photos?offset=0&limit=40","/v1/photo/1"}){
                HttpsURLConnection c=(HttpsURLConnection)peer.url(route).openConnection();
                peer.secure(c);
                boolean allowed=!peer.family&&(route.equals(path)||route.equals("/v1/status"));
                if(allowed!="1".equals(c.getRequestProperty("X-Shiguang-Search")))throw new AssertionError("scope");
                if(c.getReadTimeout()!=(!peer.family&&route.equals(path)?180000:30000))throw new AssertionError("timeout");
                c.disconnect();
            }
        }
        System.out.println("Personal search opt-in, full Chinese query and family search isolation OK");
        if(!member.groupPath("months").equals("/v1/groups?view=months")||
            !member.pagePath(40,40,"","months","2023-08").equals(
                "/v1/photos?offset=40&limit=40&view=months&group=2023-08"))throw new AssertionError("family dates");
        for(String scope:new String[]{"map","people","smart","videos","albums"}){
            if(!owner.permits(scope)||member.permits(scope))throw new AssertionError("scope boundary");
            try{member.pagePath(0,40,"",scope,"videos".equals(scope)?"":"abc");throw new AssertionError();}
            catch(java.io.IOException expected){}
            try{member.groupPath(scope);throw new AssertionError();}
            catch(java.io.IOException expected){}
        }
        try{member.videoPath(42);throw new AssertionError("family video leak");}
        catch(java.io.IOException expected){}
        if(!owner.pagePath(0,40,"","all","").equals(Peer.listPath(0,40,""))||
           !owner.pagePath(0,40,"2024","videos","").equals("/v1/photos?offset=0&limit=40&q=2024&view=videos")||
           !owner.videoPath(25).equals("/v1/video/25")||
           !owner.groupPath("map").equals("/v1/map")||
           !owner.pagePath(0,40,"","map","30123:-15799").endsWith("&view=map&group=30123%3A-15799"))
           throw new AssertionError("views");
        for(String kind:new String[]{"albums","people","smart"}){
            String title="晓星 + 花草 #旅行 & 朋友..";
            String link=owner.url(owner.pagePath(0,40,"2023",kind,title)).toString();
            if(!owner.groupPath(kind).equals("/v1/groups?view="+kind)||
                !java.net.URLDecoder.decode(link.substring(link.lastIndexOf("&group=")+7),"UTF-8").equals(title))
                throw new AssertionError("group escaping");
        }
        HttpsURLConnection mismatch=(HttpsURLConnection)new java.net.URL("https://192.168.1.6:48629/v1/video/25").openConnection();
        try{owner.secure(mismatch);throw new AssertionError("wrong server");}catch(java.io.IOException expected){}
        if(mismatch.getRequestProperty("Authorization")!=null)throw new AssertionError("token leak");
        mismatch.disconnect();
        videoCheck();
        System.out.println("Timeline, scopes, group UTF-8, map key, family bounds, video ranges and seeks OK");
        try{new Peer(qr).familySecret();throw new AssertionError("temporary pairing persisted");}
        catch(IllegalStateException expected){}
        for(String host:new String[]{"10.0.0.1","192.168.100.7","172.31.200.77","100.64.0.1","100.127.255.254"}){
            String code=data(host).replace("FA1","FAM1").replace("48629","48630");
            Peer account=new Peer(code);
            if(!account.family||!new String(account.familySecret(),java.nio.charset.StandardCharsets.US_ASCII).equals(code))
                throw new AssertionError("invalid FAM1 pairing");
            HttpsURLConnection conn=(HttpsURLConnection)account.url("/v1/status").openConnection();
            account.secure(conn);
            if(conn.getInstanceFollowRedirects())throw new AssertionError("redirects");
            conn.disconnect();
        }
        for(String host:new String[]{"100.63.255.254","100.128.0.1","8.8.8.8","http://10.0.0.1","127.0.0.1"}){
            try{new Peer(data(host).replace("FA1","FAM1").replace("48629","48630"));throw new AssertionError("bad host");}
            catch(IllegalArgumentException expected){}
        }
        for(String bad:new String[]{data("100.64.0.1"),qr.replace("FA1","FAM1"),qr.replace("FA1","FAM2")}){
            try{new Peer(bad);throw new AssertionError("zone mismatch");}
            catch(IllegalArgumentException expected){}
        }
        System.out.println("FAM1 private networks, shared-space boundaries, FA1 isolation and no-save checks OK");
        for(String bad:new String[]{qr.substring(1),qr+"a",qr.replace("48629","65536"),qr.replace("48629","0"),qr.substring(0,qr.length()-1)}){
            try{new Peer(bad);throw new AssertionError();}catch(IllegalArgumentException good){}
        }
        BitMatrix matrix=new QRCodeWriter().encode(qr,BarcodeFormat.QR_CODE,385,385);
        byte[] pixel=new byte[385*385];
        for(int y=0;y<385;y++)for(int x=0;x<385;x++)pixel[y*385+x]=matrix.get(x,y)?0:(byte)255;
        LuminanceSource source=new PlanarYUVLuminanceSource(pixel,385,385,0,0,385,385,false);
        String result=new QRCodeReader().decode(new BinaryBitmap(new HybridBinarizer(source))).getText();
        if(!qr.equals(result))throw new AssertionError();
        if(args.length==1){
            try(java.io.InputStream in=java.nio.file.Files.newInputStream(java.nio.file.Paths.get(args[0]))){
                java.security.cert.X509Certificate cert=(java.security.cert.X509Certificate)
                    java.security.cert.CertificateFactory.getInstance("X.509").generateCertificate(in);
                String pin=Peer.hex(java.security.MessageDigest.getInstance("SHA-256").digest(cert.getEncoded()));
                Peer correct=new Peer(qr.replace("a".repeat(64),pin));
                if(!correct.matches(cert)||new Peer(qr).matches(cert))throw new AssertionError("pin mismatch");
                System.out.println("Real X509 DER pin match and mismatch OK");
            }
        }
        System.out.println("4 private targets; 15 invalid codes rejected; redirects disabled; QR roundtrip OK");
    }

    static void videoCheck()throws Exception{
        int chunk=VideoRanges.CHUNK;
        long size=(5L<<30)+61;
        int[] calls={0};
        VideoRanges data=new VideoRanges(size,(start,target,count)->{
            calls[0]++;
            if(start<0||count>chunk||start+count>size)throw new AssertionError("out of bounds");
            for(int i=0;i<count;i++)target[i]=(byte)((start+i)%251);
        });
        byte[] buf=new byte[4096];
        for(long at:new long[]{0,42,chunk-12,size-61,size-1,78}){
            int n=data.read(at,buf,16,100);
            if(n!=Math.min(100,Math.min(size-at,chunk-at%chunk)))throw new AssertionError("range length");
            for(int i=0;i<n;i++)if(buf[i+16]!=(byte)((at+i)%251))throw new AssertionError("range data");
        }
        if(calls[0]!=2 || data.read(size,buf,0,20)!=-1||
            !VideoRanges.validRange("bytes 3-6/20",4,3,4,20)||
            VideoRanges.validRange("bytes 3-6/21",4,3,4,20)||
            VideoRanges.validRange("bytes 3-6/20",3,3,4,20)||
            VideoRanges.validRange("bytes 4-7/20",4,3,4,20))throw new AssertionError("range contract");
        try{data.read(-1,buf,0,5);throw new AssertionError("negative position");}
        catch(java.io.IOException good){}
    }
}
