"""Build a tab-first Korean PDF, retaining the previous manual's content."""
from pathlib import Path
from copy import deepcopy
import re,json
from html import escape
import lxml.html
from PIL import Image as PILImage
from reportlab.platypus import SimpleDocTemplate,Paragraph,Spacer,Table,TableStyle,PageBreak,Flowable,KeepTogether
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.colors import HexColor,white
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib.utils import ImageReader
from pypdf import PdfReader

ROOT=Path(__file__).resolve().parent.parent
SOURCE=ROOT/'docs/USER_MANUAL_KO.html'
OUT=ROOT/'output/pdf/업스케일러_탭별_사용매뉴얼.pdf'
OUT.parent.mkdir(parents=True,exist_ok=True)
ASSETS=ROOT/'docs/assets/manual_v2'
QA=ROOT/'tmp/pdfs/manual_v2';QA.mkdir(parents=True,exist_ok=True)
capture_layout=json.loads((ASSETS/'capture_layout.json').read_text(encoding='utf-8'))
tree=lxml.html.fromstring(SOURCE.read_text(encoding='utf-8'))
sections={s.get('id'):list(s.find('main')) for s in tree.xpath('//section')}
# Keep the original section indexing while placing the new drag note on page 2.
drag_note=sections['install'].pop(2)
assert '드래그' in drag_note.text_content()
pdfmetrics.registerFont(TTFont('MG','C:/Windows/Fonts/malgun.ttf'))
pdfmetrics.registerFont(TTFont('MGB','C:/Windows/Fonts/malgunbd.ttf'))
pdfmetrics.registerFontFamily('MG',normal='MG',bold='MGB')
INK=HexColor('#1E3145'); TEAL=HexColor('#087C84');GRAY=HexColor('#526577'); LIGHT=HexColor('#EDF5F6')
S={
 'body':ParagraphStyle('body',fontName='MG',fontSize=10.1,leading=16.5,textColor=INK,wordWrap='CJK',spaceAfter=8),
 'small':ParagraphStyle('small',fontName='MG',fontSize=8.3,leading=12.5,textColor=GRAY,wordWrap='CJK',spaceAfter=7),
 'h':ParagraphStyle('h',fontName='MGB',fontSize=12.3,leading=19,textColor=TEAL,spaceBefore=12,spaceAfter=7,keepWithNext=True),
 'cell':ParagraphStyle('cell',fontName='MG',fontSize=9.1,leading=14.5,textColor=INK,wordWrap='CJK'),
 'title':ParagraphStyle('title',fontName='MGB',fontSize=23,leading=31,textColor=INK,wordWrap='CJK',spaceAfter=10),
 'label':ParagraphStyle('label',fontName='MGB',fontSize=9,leading=15,textColor=TEAL,spaceAfter=8),
}
story=[];expected=[];used=set();page_plan=[];WIDTH=499;COMPACT=False
def inline(e):
 out=escape(e.text or '')
 for ch in e:
  if ch.tag=='br':out+='<br/>'
  else:
   x=inline(ch)
   out+=('<b>'+x+'</b>') if ch.tag in ('b','strong') else x
  out+=escape(ch.tail or '')
 return out
def p(t,kind='body'):return Paragraph(t,S[kind])
def add(t,kind='body'):story.append(p(t,kind))
def box(t):
 t=Table([[p(t)]],colWidths=[499])
 t.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,-1),LIGHT),('LINEBEFORE',(0,0),(0,-1),2,TEAL),('LEFTPADDING',(0,0),(-1,-1),12),('RIGHTPADDING',(0,0),(-1,-1),12),('TOPPADDING',(0,0),(-1,-1),9),('BOTTOMPADDING',(0,0),(-1,-1),8)]))
 story.append(t);story.append(Spacer(1,8))
def table(rows,widths=None):
 if widths is None:widths=[WIDTH/len(rows[0])]*len(rows[0])
 cellstyle=ParagraphStyle('compact',parent=S['cell'],fontSize=8.8,leading=13.5) if COMPACT else S['cell']
 t=Table([[Paragraph(x,cellstyle) for x in row] for row in rows],colWidths=widths,repeatRows=1,hAlign='LEFT')
 pad=4 if COMPACT else 7
 t.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),HexColor('#DCEDEF')),('ROWBACKGROUNDS',(0,1),(-1,-1),[white,HexColor('#F5F7FA')]),('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),9),('RIGHTPADDING',(0,0),(-1,-1),9),('TOPPADDING',(0,0),(-1,-1),pad),('BOTTOMPADDING',(0,0),(-1,-1),pad),('LINEBELOW',(0,0),(-1,0),.6,TEAL)]))
 story.append(t);story.append(Spacer(1,9))
def convert(e,track=True):
 global story,WIDTH
 tag=e.tag
 if tag in ('h1','h2'):return
 if tag in ('p','aside','h3','li'):
  if track:expected.append(e.text_content())
  if tag=='aside':box(inline(e))
  elif tag=='h3':add(inline(e),'h')
  else:add(inline(e),'small' if e.get('class')=='small' else 'body')
 elif tag in ('ol','ul'):
  for i,li in enumerate(e,1):
   if track:expected.append(li.text_content())
   add(f'<b>{i}.</b>  '+inline(li) if tag=='ol' else '•  '+inline(li))
 elif tag=='table':
  rows=[]
  for tr in e.xpath('.//tr'):
   cells=tr.xpath('./th|./td');row=[]
   for c in cells:
    if track:expected.append(c.text_content())
    row.append(('<b>'+inline(c)+'</b>') if c.tag=='th' else inline(c))
   rows.append(row)
  widths=[float(c.get('style').split(':')[1].replace('%',''))*WIDTH/100 for c in e.xpath('./colgroup/col')]
  table(rows,widths or None)
 elif tag=='div':
  if e.get('class') in ('wipe-demo','timeline'):return
  if e.get('class')=='two':
   saved=story;prior=WIDTH;WIDTH=240;columns=[]
   for child in e:
    story=[];convert(child,track);columns.append(story)
   story=saved;WIDTH=prior
   t=Table([columns],colWidths=[249.5,249.5])
   t.setStyle(TableStyle([('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),0),('RIGHTPADDING',(0,0),(-1,-1),9),('TOPPADDING',(0,0),(-1,-1),0)]))
   story.append(t);return
  for c in e:convert(c,track)
 elif tag=='figure':return
def use(key,*indexes):
 for idx in indexes:
  assert (key,idx) not in used,(key,idx)
  used.add((key,idx));convert(sections[key][idx])
def page(chapter,title,mode='基本',sub=''):
 if page_plan:story.append(PageBreak())
 page_plan.append((chapter,title,mode))
 add(f'{chapter}  /  '+('기본 사용법' if mode=='basic' else '고급·상세 설명' if mode=='advanced' else '시작 안내'),'label')
 add(title,'title')
 if sub:add(sub,'small')

class Screen(Flowable):
 """Place unchanged app captures with vector number labels; omit empty log areas."""
 def __init__(self,name,strips,marks):
  Flowable.__init__(self)
  self.file=ASSETS/name;self.strips=strips;self.marks=marks
  self.imw,self.imh=PILImage.open(self.file).size
  content_height=sum(b-a for a,b in strips)
  self.scale=min(499/self.imw,(260 if name=='tab_video.jpg' else 330)/content_height)
  self.width=self.imw*self.scale;self.hAlign='CENTER'
  self.height=sum(b-a for a,b in strips)*self.scale+8*(len(strips)-1)
 def draw(self):
  c=self.canv;top=self.height
  for i,(a,b) in enumerate(self.strips):
   h=(b-a)*self.scale;bottom=top-h
   c.saveState();clip=c.beginPath();clip.rect(0,bottom,self.width,h);c.clipPath(clip,stroke=0)
   c.drawImage(str(self.file),0,top+(a-self.imh)*self.scale,width=self.width,height=self.imh*self.scale)
   c.restoreState()
   c.setStrokeColor(HexColor('#C7D5DF'));c.setLineWidth(.5);c.rect(0,bottom,self.width,h,fill=0,stroke=1)
   for num,x,y in self.marks:
    if a<=y<=b:
     xx=x*self.scale;yy=top-(y-a)*self.scale
     c.setFillColor(TEAL);c.setStrokeColor(white);c.setLineWidth(1)
     c.circle(xx,yy,7.5,stroke=1,fill=1)
     c.setFont('MGB',8.2);c.setFillColor(white);c.drawCentredString(xx,yy-3,str(num))
   top=bottom-8
def screen(name,strips,marks):
 story.append(Screen(name,strips,marks));story.append(Spacer(1,8))
 add('실제 프로그램 화면 · 번호는 아래 사용 순서와 연결됩니다. 공통 진행 상태와 빈 로그 영역은 일부 생략했습니다.','small')

page('START','업스케일러 사용 매뉴얼',sub='큰 탭 6개로 따라 하는 기본 작업과 고급 옵션 안내')
use('start',1,2)
add('필요한 탭으로 바로 이동하세요','h')
table([['하고 싶은 일 / 탭','기본','상세'],['영상 업스케일','3쪽','4쪽'],['이미지 업스케일','5쪽','6쪽'],['영상 노이즈 제거','7쪽','8쪽'],['이미지 노이즈 제거','9쪽','10쪽'],['생성용 이미지 보정','11쪽','12~13쪽'],['원본·결과 비교','14쪽','15~16쪽']],[345,77,77])
add('이 매뉴얼을 읽는 순서','h')
add('<b>처음 실행 2쪽 → 필요한 탭의 기본 사용법 → 결과 비교 14쪽</b> 순서로 따라 하세요. 옵션이 궁금할 때만 각 탭의 고급·상세 설명을 읽으면 됩니다.')
table([['공통 참고','위치'],['문제 해결','17쪽'],['설치 파일 종류·추가 엔진','18쪽'],['다른 컴퓨터로 옮기기·핵심 용어','19쪽']],[399,100])
add('2026년 12월 11일 기준. 드래그 입력·ProRes 422 LT·이미지 채도·밝기 영역 선택를 반영했습니다. 화면은 실제 프로그램의 큰 탭 6개를 사용했습니다.','small')

page('준비','압축을 풀고 처음 실행하기','basic')
use('install',1,6)
box('<b>먼저 짧게 시험하세요.</b><br/>영상 한 개나 이미지 한 장으로 결과를 확인한 뒤 긴 영상이나 폴더 전체에 적용합니다. 하단의 <b>처리 시작</b>은 현재 선택한 작업 탭을 실행합니다. 비교 탭은 <b>비교 창 열기</b>를 사용합니다.')
expected.append(drag_note.text_content());add(inline(drag_note),'small')
add('공통 작업 흐름','h')
table([['순서','할 일'],['1. 탭 선택','영상/이미지, 확대/노이즈 제거/보정 중 목적에 맞는 탭을 엽니다.'],['2. 원본 선택','입력 파일 또는 입력 폴더를 지정합니다.'],['3. 결과 위치 지정','새 파일 이름이나 별도 결과 폴더를 지정합니다.'],['4. 옵션 확인','각 탭의 기본 사용법에 있는 시작값을 확인합니다.'],['5. 처리와 비교','처리를 시작하고, 완료되면 원본·결과 비교 탭에서 확인합니다.']],[110,389])
add('포터블 ZIP·EXE 단독·Python 소스의 차이, 그래픽 드라이버와 추가 엔진 조건은 18쪽에 있습니다.','small')

page('TAB 01','영상 업스케일','basic','영상 한 개를 2배로 확대하기')
screen('tab_video.jpg',**capture_layout['tab_video.jpg'])
use('video',2,3,4)
add('처리 방식·출력 형식·비트레이트의 자세한 차이는 다음 쪽을 참고하세요.','small')

page('TAB 01','처리 방식과 출력 형식','advanced')
use('formats',1,2,3,4,5,6,7,8)

page('TAB 02','이미지 업스케일','basic','한 장으로 시험한 뒤 폴더 전체에 적용하기')
screen('tab_image.jpg',**capture_layout['tab_image.jpg'])
use('image',1)
box('<b>투명 배경이 필요하다면</b><br/>출력 형식에서 <b>PNG (투명도/무손실)</b> 또는 WebP를 선택하세요. 기본 PNG는 알파 없음입니다. 형식별 설명은 다음 쪽에 있습니다.')

page('TAB 02','출력 형식과 형태 보존','advanced')
use('image',2,3,4,5,6,7)

page('TAB 03','영상 노이즈 제거','basic','영상의 얼룩과 발광부 노이즈 줄이기')
use('clean-video',1)
screen('tab_clean_video.jpg',**capture_layout['tab_clean_video.jpg'])
# The original 'below table' is now on the following detailed page.
e=deepcopy(sections['clean-video'][2])
for node in e.iter():
 if node.text:node.text=node.text.replace('아래 표를 보고','다음 쪽 표를 보고')
e[-1].text='설정을 확인한 뒤 ‘처리 시작’을 누릅니다. '+(e[-1].text or '')
convert(e);used.add(('clean-video',2))
add('④의 원본 비교는 처리 완료 후 원본·결과 비교 탭에서 진행합니다.','small')

page('TAB 03','노이즈 유형과 처리 장치','advanced')
use('clean-video',3,4,5,6,7)

page('TAB 04','이미지 노이즈 제거','basic','원본 크기를 유지하면서 노이즈 줄이기')
screen('tab_clean_image.jpg',**capture_layout['tab_clean_image.jpg'])
use('clean-image',1)
box('<b>시작값</b><br/>제거 강도 <b>강하게</b> · 가는 선 보호 <b>2 px</b> · 저장 품질 <b>최고 품질</b>로 한 장을 시험하세요. 원본 유지 비율을 높이면 형태와 함께 노이즈도 돌아올 수 있습니다.')

page('TAB 04','작업 순서와 결과 관리','advanced')
use('clean-image',2,3,4,5,6,7,8)

page('TAB 05','생성용 이미지 보정','basic','입력 선택 → 큰 미리보기 → 보정 → 이미지 저장')
use('prepare',1)
screen('tab_prepare.jpg',**capture_layout['tab_prepare.jpg'])
use('prepare',3)
add('③ 수치·슬라이더 조절과 ④ 원본·보정 비교는 ②로 연 큰 미리보기 창에서 합니다. 본창에는 ①·②·⑤만 표시했습니다.','small')

page('TAB 05','보정 수치와 미리보기','advanced')
COMPACT=True
use('prepare',4,5)
use('tone',1,2,3,4,5)
COMPACT=False

page('TAB 05','첫·끝 프레임과 프리셋','advanced','같은 보정값을 저장하고 다시 불러오기')
use('presets',1)
add('첫 프레임에서 저장하기','h')
first=sections['presets'][2].xpath('.//ol')[0];convert(first)
add('끝 프레임에 적용하기','h')
use('presets',3,4,5,6,7,8)
add('본창과 큰 미리보기에서 같은 프리셋 목록을 사용합니다.','small')

page('TAB 06','원본·결과 비교','basic','A 원본과 B 결과를 같은 위치에서 살펴보기')
screen('tab_compare.jpg',**capture_layout['tab_compare.jpg'])
use('compare',1)
box('<b>비교는 ‘처리 시작’이 아니라 ‘비교 창 열기’입니다.</b><br/>④의 확대·A/B 전환·세부 확인은 ③으로 연 비교 창에서 합니다. 비교 창의 모드와 소리·시차 설명은 다음 쪽에 있습니다.')
add('GPU 비교 플레이어가 없는 환경에서는 설치 안내가 나올 수 있습니다. 필요하면 비교 방식에서 <b>기존 CPU (8비트 미리보기)</b>를 선택할 수 있습니다. CPU 미리보기와 고정밀 GPU 표시는 구분해 확인하세요.','small')

page('TAB 06','비교 모드와 정밀도','advanced')
use('compare',3,4,5,6)
add('권장 확인 순서','h')
table([['확인 대상','살펴볼 내용'],['가는 선·얼굴·의상','형태가 뭉개지거나 원래 없던 디테일이 생겼는지 봅니다.'],['암부·발광부','얼룩·띠·갈라짐이 줄었는지 확인합니다.'],['같은 시각과 같은 위치','확대·이동·시차를 맞춘 뒤 A/B를 전환합니다.']],[140,359])

page('TAB 06','비교 구간과 단축키','advanced')
use('keys',1,2,4,5,6)

page('공통 참고','문제 해결','advanced')
use('trouble',1,2)

page('공통 참고','설치 파일과 추가 엔진','advanced')
use('install',2,3,4,5)

page('공통 참고','다른 컴퓨터로 옮기기와 용어','advanced')
use('move',1,2,3,4,5,6)

class ManualDoc(SimpleDocTemplate):
 def afterFlowable(self,f):
  if isinstance(f,Paragraph) and f.style.name=='title':
   title=f.getPlainText();key='page'+str(self.page)
   self.canv.bookmarkPage(key);self.canv.addOutlineEntry(title,key,0,False)
def footer(c,d):
 w,h=d.pagesize
 c.setStrokeColor(HexColor('#D5E1E6'));c.setLineWidth(.5);c.line(48,44,w-48,44)
 c.setFont('MG',8);c.setFillColor(GRAY)
 c.drawString(48,29,'AI 영상 클린·업스케일러  |  탭별 사용 매뉴얼')
 c.drawRightString(w-48,29,f'{d.page:02d} / {len(page_plan):02d}')
doc=ManualDoc(str(OUT),pagesize=(595.28,841.89),leftMargin=48,rightMargin=48,topMargin=39,bottomMargin=59,title='업스케일러 탭별 사용 매뉴얼',author='')
doc.build(story,onFirstPage=footer,onLaterPages=footer)
r=PdfReader(OUT)
norm=lambda t:re.sub(r'\s+','',t)
alltext=norm(''.join(x.extract_text() for x in r.pages))
missing=[t for t in expected if norm(t) not in alltext]
assert not missing,missing
# Audit every original substantive paragraph/list item/table cell, including nested lists.
original=[]
for key,els in sections.items():
 if key=='start':continue
 for el in els:
  for v in el.iter():
   if v.tag in ('p','aside','li','td','th') and not any(a.tag=='figure' for a in v.iterancestors()):
    txt=v.text_content()
    if key=='clean-video':txt=txt.replace('아래 표를 보고','다음 쪽 표를 보고')
    original.append((key,txt))
lost=[(key,t) for key,t in original if norm(t) not in alltext]
assert not lost,lost
assert norm(drag_note.text_content()) in alltext
assert '압축품질메뉴와비트레이트유지옵션은적용하지않습니다' not in alltext
assert 'MOVAppleProRes422LT' in alltext
assert len(r.pages)==len(page_plan),(len(r.pages),len(page_plan))
assert len(r.pages)==19
for i,(_,title,_) in enumerate(page_plan):assert norm(title) in norm(r.pages[i].extract_text()),(i,title)
images=[(i+1,len(pg.images)) for i,pg in enumerate(r.pages) if pg.images]
assert [n for n,_ in images]==[3,5,7,9,11,14],images
(QA/'content_audit.json').write_text(json.dumps({'pages':len(r.pages),'original_content_units':len(original),'source_html_verified':True,'missing':lost,'screenshots':images,'numbering_review':{'video':'1 input, 2 output, 3 options/start, 4 comparison tab','image':'1 file/folder, 2 output, 3 scale/type, 4 output format/start','video_denoise':'1 input/output/strength, 2 modes, 3 glow/filter, 4 start then compare','image_denoise':'1 input, 2 output, 3 strength, 4 device, 5 start','prepare':'1 input/output, 2 preview, 5 start; steps 3/4 explicitly in separate preview','compare':'1 tab, 2 A/B, 3 open; step 4 explicitly in separate comparison window'},'page_plan':page_plan},ensure_ascii=False,indent=2),encoding='utf-8')
print('PDF:',OUT)
print('Pages:',len(r.pages),'Original content units checked:',len(original),'Missing:',len(lost),'Screens:',images)
