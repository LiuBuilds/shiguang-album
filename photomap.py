"""Offline, pannable Web Mercator photo map. No network or address lookup."""
import gzip
import json
from math import log2, radians, tan, cos, asinh, atan, sinh, degrees, pi, floor, log10
from functools import lru_cache
from pathlib import Path
from collections import defaultdict

from PySide6.QtCore import Qt, QPointF, QRectF, QRect, Signal
from PySide6.QtGui import QPainter, QPainterPath, QPen, QColor, QImage, QTransform
from PySide6.QtWidgets import QWidget

from theme import btn,box
from gallery import font,pixmap
from art import BLUE


def project(lon,lat):
    return (lon+180)/360, .5-asinh(tan(radians(max(-85.0511,min(85.0511,lat)))))/(2*pi)


def location(x,y):
    return (x%1)*360-180, degrees(atan(sinh((.5-y)*2*pi)))


@lru_cache(maxsize=1)
def basemap():
    with gzip.open(Path(__file__).parent/"assets"/"world.json.gz","rt",encoding="utf8") as f:
        geo=json.load(f)
    layers=[]
    for layer in ("land","lakes","rivers"):
        parts=[]
        for ring in geo[layer]:
            if len(ring)<2:
                continue
            p=QPainterPath()
            p.moveTo(*project(*ring[0]))
            for point in ring[1:]:
                p.lineTo(*project(*point))
            if layer!="rivers":
                p.closeSubpath()
            parts.append((p.boundingRect(),p))
        layers.append(parts)
    cities=[(*project(lon,lat),str(name),int(pop or 0)) for lon,lat,name,pop in geo["cities"]]
    return layers,cities


class PhotoMap(QWidget):
    picked=Signal(object)

    def __init__(self):
        super().__init__()
        self.setMinimumSize(450,270)
        self.setMouseTracking(True)
        self.points=[]
        self.hits=[]
        self.cache=None
        self.center=QPointF(.56,.42)
        self.zoom=1.5
        self.down=None
        self.want_fit=True
        self.tools=QWidget(self)
        controls=box(self.tools,False,0,5)
        for name,action in [("−",lambda:self.adjust(-1)),("+",lambda:self.adjust(1)),("显示全部",self.fit)]:
            b=btn(name,action)
            b.setStyleSheet("QPushButton{background:white;border:1px solid #d8e4ec;color:#235587;font-weight:600;padding:5px 11px;} QPushButton:hover{background:#ebf1ff;}")
            controls.addWidget(b)
        self.tools.adjustSize()
        self.setCursor(Qt.OpenHandCursor)

    def load(self,items,reset):
        self.points=[(*project(i["longitude"],i["latitude"]),i) for i in items]
        self.want_fit=reset or self.want_fit
        self.update()

    def resizeEvent(self,event):
        self.tools.move(self.width()-self.tools.width()-12,12)
        self.cache=None
        super().resizeEvent(event)

    def fit(self):
        if self.points:
            xs=sorted(x for x,y,item in self.points)
            ys=[y for x,y,item in self.points]
            # Find the shortest arc, including trips across the international date line.
            edges=xs+[xs[0]+1]
            gap,idx=max((b-a,i) for i,(a,b) in enumerate(zip(edges,edges[1:])))
            dx,dy=max(1e-6,1-gap),max(1e-6,max(ys)-min(ys))
            self.center=QPointF((edges[idx+1]+dx/2)%1,(max(ys)+min(ys))/2)
            scale=min((self.width()-160)/dx,(self.height()-145)/dy)
            self.zoom=min(10,max(0.0,log2(max(1,scale/256))))
        else:
            self.center=QPointF(.55,.43)
            self.zoom=max(0,log2(self.width()/256))
        self.want_fit=False
        self.cache=None
        self.update()

    def adjust(self,steps,point=None):
        point=point or QPointF(self.width()/2,self.height()/2)
        offset=point-QPointF(self.width()/2,self.height()/2)
        z=min(17,max(0,self.zoom+steps))
        self.center+=offset*((2**(-self.zoom)-2**(-z))/256)
        self.zoom=z
        self.clamp()

    def clamp(self):
        self.center=QPointF(self.center.x()%1,min(1,max(0,self.center.y())))
        self.cache=None
        self.update()

    def wheelEvent(self,e):
        self.adjust(e.angleDelta().y()/120,e.position())
        e.accept()

    def mousePressEvent(self,e):
        if e.button()==Qt.LeftButton:
            self.down=e.position()
            self.base=QPointF(self.center)
            self.setCursor(Qt.ClosedHandCursor)

    def hover(self,point):
        for rect,items in reversed(self.hits):
            if rect.contains(point):
                return items
        return None

    def mouseMoveEvent(self,e):
        if self.down is not None:
            self.center=self.base-(e.position()-self.down)/(256*2**self.zoom)
            self.clamp()
        else:
            self.setCursor(Qt.PointingHandCursor if self.hover(e.position()) else Qt.OpenHandCursor)

    def mouseReleaseEvent(self,e):
        if self.down is not None and (e.position()-self.down).manhattanLength()<6:
            group=self.hover(e.position())
            if group:
                self.picked.emit(group)
        self.down=None
        self.setCursor(Qt.OpenHandCursor)

    def paintEvent(self,e):
        if self.want_fit:
            self.fit()
        scale=256*2**self.zoom
        left=self.width()/2-self.center.x()*scale
        top=self.height()/2-self.center.y()*scale
        if self.cache is None:
            self.cache=self.render_land(left,top,scale)
        p=QPainter(self)
        p.drawImage(0,0,self.cache)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        buckets=defaultdict(list)
        for x,y,item in self.points:
            sx=left+scale*(x+round(self.center.x()-x))
            sy=top+scale*y
            if -25<=sx<=self.width()+25 and -10<=sy<=self.height()+60:
                buckets[(int(sx//81),int(sy//78))].append((sx,sy,item))
        self.hits=[]
        for pts in sorted(buckets.values(),key=len):
            x=sum(t[0] for t in pts)/len(pts)
            y=sum(t[1] for t in pts)/len(pts)
            items=[t[2] for t in pts]
            rect=QRectF(x-25,y-58,50,50)
            self.hits.append((rect.adjusted(-5,-6,12,9),items))
            p.setBrush(QColor("#294983"))
            p.setPen(QPen(Qt.white,1.5))
            p.drawEllipse(QPointF(x,y),4,4)
            p.drawLine(QPointF(x,y-9),QPointF(x,y-3))
            p.setPen(QPen(Qt.white,4))
            p.drawRoundedRect(rect,10,10)
            photo=pixmap(items[0]["thumb"])
            if not photo.isNull():
                clip=QPainterPath()
                clip.addRoundedRect(rect,9,9)
                p.setClipPath(clip)
                ratio=min(photo.width(),photo.height())
                p.drawPixmap(rect,photo,QRectF((photo.width()-ratio)/2,(photo.height()-ratio)/2,ratio,ratio))
                p.setClipping(False)
            p.setFont(font(12,True))
            label=f"{len(items):,}"
            w=max(p.fontMetrics().horizontalAdvance(label)+13,23)
            tag=QRectF(rect.right()-w+12,rect.top()-7,w,22)
            p.setPen(QPen(Qt.white,1.5))
            p.setBrush(QColor(BLUE))
            p.drawRoundedRect(tag,11,11)
            p.setPen(Qt.white)
            p.drawText(tag,Qt.AlignCenter,label)
        p.end()

    def render_land(self,left,top,scale):
        output=QImage(self.size(),QImage.Format_RGB32)
        water=QColor("#baddef")
        output.fill(water)
        layers,cities=basemap()
        p=QPainter(output)
        p.setRenderHint(QPainter.Antialiasing)
        for offset in [-1,0,1]:
            lx=left+offset*scale
            visible=QRectF(-lx/scale,-top/scale,self.width()/scale,self.height()/scale)
            if not visible.intersects(QRectF(0,0,1,1)):
                continue
            p.setTransform(QTransform(scale,0,0,scale,lx,top))
            for i,layer in enumerate(layers):
                if i and self.zoom<3:
                    continue
                path=QPainterPath()
                for bounds,part in layer:
                    if (visible.intersects(bounds)
                            and max(bounds.width(),bounds.height())*scale>.6):
                        path.addPath(part)
                if i==2:
                    pen=QPen(QColor("#90c5df"),1.15)
                    pen.setCosmetic(True)
                    p.strokePath(path,pen)
                else:
                    p.fillPath(path,water if i else QColor("#e1eddc"))
            p.resetTransform()
        p.setPen(QPen(QColor(125,160,167,40),1,Qt.DotLine))
        step=2.0**round(log2(155*360/scale))
        for i in range(int(self.width()/100)+3):
            x=left+scale/360*(step*(i+floor(-left*360/scale/step)))
            p.drawLine(int(x),0,int(x),self.height())
        occupancy=[]
        p.setFont(font(13,True))
        for x,y,name,pop in cities:
            px=left+scale*(x+round(self.center.x()-x))
            py=top+scale*y
            if px<0 or px>self.width()-18 or py<14 or py>self.height()-29:
                continue
            if self.zoom<4 and pop<2000000:
                break
            if self.zoom<6 and pop<300000:
                break
            label=QRectF(px+5,py-11,p.fontMetrics().horizontalAdvance(name)+6,22)
            if any(a.intersects(label) for a in occupancy):
                continue
            occupancy.append(label.adjusted(-22,-12,22,12))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#6c8592"))
            p.drawEllipse(QPointF(px,py),2.2,2.2)
            p.setPen(QColor("#fafffa"))
            for dx,dy in ((-1,0),(1,0),(0,-1),(0,1)):
                p.drawText(label.translated(dx,dy),Qt.AlignCenter,name)
            p.setPen(QColor("#435d67"))
            p.drawText(label,Qt.AlignCenter,name)
        lon,lat=location(self.center.x(),self.center.y())
        per_px=40075016.69*cos(radians(lat))/scale
        step=10**floor(log10(110*per_px))
        size=next(m*step for m in (5,2,1) if m*step<=110*per_px)
        units=f"{size/1000:g} km" if size>=1000 else f"{size:g} m"
        length=round(size/per_px)
        p.setFont(font(11,True))
        p.setPen(QColor("#476376"))
        p.drawLine(14,self.height()-10,14+length,self.height()-10)
        p.drawText(14,self.height()-15,units)
        p.drawText(self.rect().adjusted(0,0,-10,-9),Qt.AlignRight|Qt.AlignBottom,
                   f"{lat:.4f}°, {lon:.4f}°   ·   离线底图  Natural Earth")
        p.end()
        return output
