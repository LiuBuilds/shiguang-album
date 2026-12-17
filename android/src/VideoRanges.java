package local.shiguang.album;

import java.io.IOException;

/** Two bounded in-memory windows serve small player reads, seeks, and MP4 tail lookups. */
final class VideoRanges {
    static final int CHUNK=1024*1024;
    interface Fetch {void read(long start,byte[] data,int length)throws IOException;}
    final long size;
    private final Fetch fetch;
    private final byte[][] blocks=new byte[2][];
    private final long[] cached={-1,-1};
    private int recent;
    VideoRanges(long size,Fetch fetch){
        if(size<=0)throw new IllegalArgumentException();
        this.size=size;this.fetch=fetch;
    }
    static boolean validRange(String header,long length,long first,int count,long size){
        return length==count && first>=0 && count>0 && first<=size-count &&
               ("bytes "+first+"-"+(first+count-1)+"/"+size).equals(header);
    }
    synchronized int read(long position,byte[] target,int offset,int length)throws IOException{
        if(position<0 || offset<0 || length<0 || offset>target.length-length)throw new IOException("视频读取位置无效");
        if(length==0)return 0;
        if(position>=size)return -1;
        long first=position/CHUNK*CHUNK;
        int available=(int)Math.min(CHUNK,size-first);
        int slot=first==cached[recent]?recent:1-recent;
        if(first!=cached[slot]){
            cached[slot]=-1;
            if(blocks[slot]==null)blocks[slot]=new byte[CHUNK];
            fetch.read(first,blocks[slot],available);
            cached[slot]=first;
        }
        recent=slot;
        int skip=(int)(position-first),count=Math.min(length,available-skip);
        System.arraycopy(blocks[slot],skip,target,offset,count);
        return count;
    }
}
