package local.shiguang.album;

import android.content.Context;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.AtomicFile;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import java.util.Arrays;
import javax.crypto.*;
import javax.crypto.spec.GCMParameterSpec;

/** One FAM1 pairing on this device. Only ciphertext is written to noBackupFilesDir. */
final class FamilyVault {
    private static final String ALIAS="local.shiguang.album.family.v1";
    private static final String STORE="AndroidKeyStore";
    private static final String TRANSFORM="AES/GCM/NoPadding";
    private static final byte[] AAD=ALIAS.getBytes(StandardCharsets.US_ASCII);
    private final AtomicFile file;

    FamilyVault(Context c){file=new AtomicFile(new File(c.getNoBackupFilesDir(),"family.enc"));}
    boolean saved(){ return file.getBaseFile().isFile(); }

    private static KeyStore store() throws Exception {
        KeyStore s=KeyStore.getInstance(STORE);s.load(null);return s;
    }
    private static SecretKey key(boolean create)throws Exception {
        KeyStore s=store();
        if(s.containsAlias(ALIAS))return (SecretKey)s.getKey(ALIAS,null);
        if(!create)throw new IOException("密钥不可用");
        KeyGenerator gen=KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES,STORE);
        gen.init(new KeyGenParameterSpec.Builder(ALIAS,KeyProperties.PURPOSE_ENCRYPT|KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256).setRandomizedEncryptionRequired(true).build());
        return gen.generateKey();
    }
    void save(Peer peer)throws Exception{
        byte[] secret=peer.familySecret();
        try{
            Cipher cipher=Cipher.getInstance(TRANSFORM);
            cipher.init(Cipher.ENCRYPT_MODE,key(true));cipher.updateAAD(AAD);
            byte[] iv=cipher.getIV();
            if(iv==null||iv.length!=12)throw new IOException("设备不支持安全保存");
            byte[] ciphertext=cipher.doFinal(secret);
            FileOutputStream out=file.startWrite();
            try {
                out.write(iv);out.write(ciphertext);file.finishWrite(out);
            }catch(IOException ex){file.failWrite(out);throw ex;}
        }finally{Arrays.fill(secret,(byte)0);}
    }
    Peer read()throws Exception{
        if(!saved()||file.getBaseFile().length()>512)throw new IOException("配对不可用");
        byte[] data=file.readFully();
        if(data.length<29)throw new IOException("配对不完整");
        Cipher cipher=Cipher.getInstance(TRANSFORM);
        cipher.init(Cipher.DECRYPT_MODE,key(false),new GCMParameterSpec(128,data,0,12));
        cipher.updateAAD(AAD);
        byte[] clear=cipher.doFinal(data,12,data.length-12);
        try {
            Peer p=new Peer(new String(clear,StandardCharsets.US_ASCII));
            if(!p.family)throw new IOException("配对类型错误");
            return p;
        }finally{Arrays.fill(clear,(byte)0);}
    }
    void forget()throws Exception{
        KeyStore s=store();
        if(s.containsAlias(ALIAS))s.deleteEntry(ALIAS);
        file.delete();
        if(saved())throw new IOException("删除配对失败");
    }
}
