package local.shiguang.album;
import java.net.URL;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import javax.net.ssl.*;

final class Peer {
    final String host;
    final boolean family;
    final int port;
    private final String token, fingerprint;
    private final SSLSocketFactory sockets;
    Peer(String code) throws GeneralSecurityException {
        String[] p=code.trim().split("\\|",-1);
        family=p.length==5 && "FAM1".equals(p[0]);
        if (p.length!=5 || (!family && !"FA1".equals(p[0])) || !p[2].matches("[1-9][0-9]{0,4}") ||
            !p[3].matches("[a-f0-9]{64}") || !p[4].matches("[a-f0-9]{64}")) throw badCode();
        host=p[1]; port=Integer.parseInt(p[2]); fingerprint=p[3]; token=p[4];
        String[] parts=host.split("\\.",-1);
        if (parts.length!=4 || port>65535 || (family && port!=48630)) throw badCode();
        int[] octet=new int[4];
        for (int i=0;i<4;i++) {
            if (!parts[i].matches("0|[1-9][0-9]{0,2}")) throw badCode();
            octet[i]=Integer.parseInt(parts[i]);
            if (octet[i]>255) throw badCode();
        }
        if (!(octet[0]==10 || (octet[0]==192 && octet[1]==168) ||
               (octet[0]==172 && octet[1]>=16 && octet[1]<=31) ||
               (family && octet[0]==100 && octet[1]>=64 && octet[1]<=127))) throw badCode();
        X509TrustManager pin=new X509TrustManager(){
            public X509Certificate[] getAcceptedIssuers(){return new X509Certificate[0];}
            public void checkClientTrusted(X509Certificate[] chain,String auth) throws CertificateException{
                throw new CertificateException("仅允许客户端连接");
            }
            public void checkServerTrusted(X509Certificate[] chain,String auth) throws CertificateException{
                if (chain==null || chain.length==0 || !matches(chain[0]))
                    throw new CertificateException("电脑证书已变化");
                chain[0].checkValidity();
            }
        };
        SSLContext context=SSLContext.getInstance("TLS");
        context.init(null,new TrustManager[]{pin},null);
        sockets=context.getSocketFactory();
    }
    static IllegalArgumentException badCode(){return new IllegalArgumentException("请使用电脑端显示的完整配对码");}
    static String hex(byte[] bytes) {
        StringBuilder out=new StringBuilder(bytes.length*2);
        for(byte b:bytes) out.append(Character.forDigit(b>>4&15,16)).append(Character.forDigit(b&15,16));
        return out.toString();
    }
    boolean matches(X509Certificate certificate) throws CertificateException {
        try {
            return fingerprint.equals(hex(MessageDigest.getInstance("SHA-256").digest(certificate.getEncoded())));
        } catch(GeneralSecurityException ex){throw new CertificateException(ex);}
    }
    byte[] familySecret(){
        if(!family)throw new IllegalStateException("仅家庭空间可保存配对");
        return ("FAM1|"+host+"|"+port+"|"+fingerprint+"|"+token).getBytes(java.nio.charset.StandardCharsets.US_ASCII);
    }
    static String listPath(int start,int limit,String query)throws java.io.IOException{
        String filter=query.trim();
        return "/v1/photos?offset="+start+"&limit="+limit+(filter.isEmpty()?"":"&q="+
            java.net.URLEncoder.encode(filter,"UTF-8").replace("+","%20"));
    }
    boolean permits(String view) {
        return "all".equals(view)||"months".equals(view)||
            (!family && ("smart".equals(view)||"people".equals(view)||"albums".equals(view)||
                          "videos".equals(view)||"map".equals(view)));
    }
    String pagePath(int start,int limit,String query,String view,String group)throws java.io.IOException{
        boolean grouped=!"all".equals(view)&&!"videos".equals(view);
        if(!permits(view) || grouped==group.isEmpty() || start<0 || limit<1 || limit>100)
            throw new java.io.IOException("该相册不可用");
        String path=listPath(start,limit,query);
        if("all".equals(view))return path;
        return path+"&view="+view+(grouped?"&group="+
            java.net.URLEncoder.encode(group,"UTF-8").replace("+","%20"):"");
    }
    String groupPath(String view)throws java.io.IOException{
        if(!permits(view)||"all".equals(view)||"videos".equals(view))
            throw new java.io.IOException("该分类不可用");
        return "map".equals(view)?"/v1/map":"/v1/groups?view="+view;
    }
    String videoPath(long id)throws java.io.IOException{
        if(family || id<=0)throw new java.io.IOException("该视频不可用");
        return "/v1/video/"+id;
    }
    URL url(String path) throws java.io.IOException {
        int sep=path.indexOf('?');
        String endpoint=sep<0?path:path.substring(0,sep);
        if(!endpoint.startsWith("/v1/") || endpoint.contains("..") || path.indexOf('#')!=-1 ||
           (family && (endpoint.startsWith("/v1/video/")||endpoint.equals("/v1/map"))))
            throw new java.io.IOException("请求路径无效");
        return new URL("https",host,port,path);
    }
    void secure(HttpsURLConnection c) throws java.io.IOException {
        URL url=c.getURL();
        if(!url.getHost().equals(host) || url.getPort()!=port || !"https".equals(url.getProtocol()))
            throw new java.io.IOException("不是已配对的电脑");
        c.setSSLSocketFactory(sockets);
        c.setHostnameVerifier((h,s)->{
            try { return host.equals(h) && matches((X509Certificate)s.getPeerCertificates()[0]); }
            catch(Exception ex){ return false; }
        });
        c.setInstanceFollowRedirects(false);
        c.setUseCaches(false);
        c.setConnectTimeout(6500);
        boolean search=!family && "/v1/photos".equals(url.getPath()) && url.getQuery()!=null &&
            url.getQuery().contains("&q=") && !url.getQuery().contains("&view=videos");
        boolean people=!family && url.getQuery()!=null &&
            ("view=people".equals(url.getQuery())||url.getQuery().contains("&view=people"));
        if(search||people||(!family && "/v1/status".equals(url.getPath())))
            c.setRequestProperty("X-Shiguang-Search","1");
        // A local model cold start, including checking face candidates, may take longer.
        c.setReadTimeout(search?180000:30000);
        c.setRequestProperty("Authorization","Bearer "+token);
        c.setRequestProperty("Accept-Encoding","identity");
        c.setRequestProperty("Connection","close");
    }
}
