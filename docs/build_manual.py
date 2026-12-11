"""Build the offline Korean beginner manual HTML. Print this same HTML to PDF."""
from pathlib import Path
from html import escape
import base64

ROOT=Path(__file__).resolve().parent

def p(text,cls=''):return f'<p class="{cls}">{text}</p>'
def h(text):return f'<h3>{text}</h3>'
def ul(items):return '<ul>'+''.join(f'<li>{x}</li>' for x in items)+'</ul>'
def steps(items):return '<ol class="steps">'+''.join(f'<li>{x}</li>' for x in items)+'</ol>'
def table(headers,rows,widths=None):
    cols='' if not widths else '<colgroup>'+''.join(f'<col style="width:{w}%">' for w in widths)+'</colgroup>'
    return '<table>'+cols+'<thead><tr>'+''.join(f'<th>{v}</th>' for v in headers)+'</tr></thead><tbody>'+''.join('<tr>'+''.join(f'<td>{v}</td>' for v in row)+'</tr>' for row in rows)+'</tbody></table>'
def note(text):return '<aside>'+text+'</aside>'
def image(name,caption,cls=''):
    data=base64.b64encode((ROOT/'assets'/name).read_bytes()).decode()
    return f'<figure class="{cls}"><img src="data:image/png;base64,{data}" alt="{escape(caption)}"><figcaption>{caption}</figcaption></figure>'

pages=[]
def page(title,body,slug):pages.append((title,body,slug))

page('처음 사용하는 업스케일러 사용 안내',
    p('AI 영상 클린·업스케일러를 처음 여는 분을 위한 안내서입니다. <b>원본 선택 → 저장 위치 지정 → 옵션 확인 → 처리 시작 → 비교</b> 순서만 익히면 기본 작업을 할 수 있습니다.')+
    note('<b>처음이라면 2~3쪽부터 따라 하세요.</b><br>화질을 확인할 짧은 영상이나 이미지 한 장으로 시작하고, 결과가 마음에 들면 긴 영상이나 폴더 전체에 적용하세요.')+
    h('어떤 메뉴를 고르면 될까요')+
    table(['하고 싶은 일','선택할 탭','설명'],[
        ('동영상을 더 크게 만들기','영상 업스케일','3~4쪽'),
        ('그림이나 사진을 더 크게 만들기','이미지 업스케일','5쪽'),
        ('동영상의 얼룩과 노이즈 줄이기','영상 노이즈 제거','6쪽'),
        ('그림이나 사진의 노이즈 줄이기','이미지 노이즈 제거','7쪽'),
        ('영상 생성에 넣을 이미지의 밝기와 색 보정','생성용 이미지 보정','8~10쪽'),
        ('원본과 결과를 같은 위치에서 살펴보기','원본·결과 비교','11~12쪽')],[43,40,17])+
    h('이 안내서의 목차')+
    '<nav class="toc">'+''.join(f'<a href="#{slug}"><span>{title}</span><b>{i}</b></a>' for i,title,slug in [
        (2,'압축 해제와 첫 실행','install'),(3,'영상 한 개 확대하기','video'),(4,'처리 방식과 출력 형식','formats'),
        (5,'이미지 확대와 투명 배경','image'),(6,'영상 노이즈 제거','clean-video'),(7,'이미지 노이즈 제거','clean-image'),
        (8,'생성용 이미지 보정 시작','prepare'),(9,'보정 수치 읽는 법','tone'),(10,'첫·끝 프레임과 프리셋','presets'),
        (11,'원본과 결과 비교','compare'),(12,'비교 구간과 단축키','keys'),(13,'문제 해결','trouble'),(14,'다른 컴퓨터와 핵심 용어','move')])+'</nav>'+
    p('2026년 12월 11일 프로그램 기능 기준 · Windows 포터블 버전을 중심으로 설명합니다. 화면 예시에는 설명용 이미지와 경로를 사용했습니다.','small'), 'start')

page('압축을 풀고 처음 실행하기',
    steps([
        '<b>VideoUpscaler-Portable.zip 전체를 압축 해제합니다.</b><br>예: <code>C:\\VideoUpscaler</code>처럼 짧은 영문 경로를 사용하면 옮겨 쓰기 편합니다. ZIP 안에서 바로 실행하지 마세요.',
        '<b>풀린 폴더 안의 VideoUpscaler.exe를 실행합니다.</b><br><code>tools</code>, <code>ffmpeg</code>, DLL, 라이선스 폴더를 함께 둡니다. EXE 하나만 따로 떼어 옮기지 마세요.',
        '<b>상단 상태에서 FFmpeg와 Real-ESRGAN 준비 여부를 봅니다.</b><br>포터블에는 기본 AI 엔진과 비교 플레이어가 들어 있어 보통 별도 설치 없이 시작할 수 있습니다.',
        '<b>작업할 탭을 선택합니다.</b><br>아래쪽의 <b>처리 시작</b>은 현재 선택한 탭의 작업을 실행합니다. 입력과 출력 경로를 먼저 확인하세요.'
    ])+
    p('<b>탐색기 파일을 열린 프로그램 창에 드래그로 넣어도 됩니다.</b> 작업할 탭을 먼저 고르고 탐색기의 파일을 열려 있는 본창에 끌어놓으세요. 영상은 한 개, 이미지 작업은 한 개·여러 이미지 또는 이미지 폴더를 받습니다. 원본을 이동하거나 자동 처리하지 않습니다. 출력 위치를 확인하고 처리 시작을 누르세요. 처리 중에는 입력 변경이 차단됩니다. 이미지의 파일 선택은 Ctrl/Shift로 여러 장 선택할 수 있습니다. 선택 개수가 표시되며 첫 파일이 입력란에 보입니다. 여러 장 결과는 별도 폴더에 저장하고 중복 파일명에는 번호를 붙입니다.')+
    h('어떤 설치 파일을 받은 것인지 확인하세요')+
    table(['받은 파일','실행 방법'],[
        ('포터블 ZIP','전체 압축 해제 후 EXE 실행. 기본 기능에 별도 Python 설치 불필요.'),
        ('VideoUpscaler.exe 단독','Python은 포함되지만 외부 엔진·모델과 FFmpeg는 별도 준비가 필요할 수 있습니다. 상단 상태와 AI 엔진 설치 버튼을 확인합니다.'),
        ('Python 소스 폴더','run_video_upscaler.bat 실행. Python과 필요한 엔진을 준비하는 방식입니다. 처음 쓰는 분에게는 포터블이 간단합니다.')],[28,72])+
    h('처음에는 기본 기능으로 시작하세요')+
    ul(['기본 AI 확대에는 Vulkan을 지원하는 그래픽 드라이버가 필요합니다. AI 엔진이 동작하지 않으면 드라이버를 확인하거나 <b>일반 고품질 (Lanczos)</b> 방식으로 시험하세요.',
        '<b>고정밀 AI와 NVIDIA CUDA 영상 필터</b>는 추가 엔진이 필요합니다. 상단 <b>고정밀 엔진 설치</b>를 사용하며, 현재 설치 스크립트에는 Python 3.10과 인터넷이 필요합니다.',
        '출력 파일과 임시 캐시가 커질 수 있습니다. 긴 영상은 저장 장치의 여유 공간을 먼저 확인하세요.'])+
    note('<b>입력은 원본, 출력은 새 결과입니다.</b><br>출력 이름을 <code>장면01_2x.mov</code>처럼 구분하고 원본은 그대로 보관하세요. 상단 <b>사용 매뉴얼</b> 버튼으로 이 PDF를 바로 열 수 있습니다.'), 'install')

page('영상 한 개를 2배로 확대하기',
    image('manual_video.png','영상 업스케일 탭 예시. 입력·출력 경로는 설명용입니다.','video-shot')+
    steps([
        '<b>영상 업스케일</b> 탭에서 <b>입력 영상 → 찾아보기</b>로 원본을 고릅니다. 영상 파일 한 개를 열린 본창에 드래그해도 됩니다.',
        '<b>출력 영상</b>에서 저장할 폴더와 이름을 확인합니다. 예: <code>장면01_2x.mov</code>.',
        '애니메이션이라면 아래 시작값을 확인하고 <b>처리 시작</b>을 누릅니다.',
        '완료 알림을 확인한 뒤 <b>원본·결과 비교</b> 탭에서 가는 선·얼굴·옷·배경을 비교합니다.'
    ])+
    table(['옵션','처음 사용할 값'],[
        ('확대 / 영상 종류','2배 / 애니메이션·일러스트'),('처리 방식 / 노이즈 제거','AI (Real-ESRGAN) / 사용 안 함'),
        ('원본 보존 / 출력','원본 70% (형태 우선) / MOV Apple ProRes 422 LT (편집용)')],[30,70])+
    note('2배는 <b>가로와 세로가 각각 2배</b>입니다. 1920×1080은 3840×2160이 되고 픽셀 수는 4배가 됩니다. 진행 중 완료 예상 시각은 변할 수 있으며, 실제 완료 시각과 총 소요 시간은 완료 후 표시됩니다.'), 'video')

page('처리 방식과 출력 형식 고르기',
    p('처리 방식은 “어떻게 확대할지”, 출력 형식은 “어떤 파일로 저장할지”입니다. 빠르게 작업하려면 기본 AI로 시작하고, 원본의 높은 계조를 유지해야 할 때 고정밀 방식을 검토하세요.')+
    table(['처리 방식','특징과 선택 기준'],[
        ('AI (Real-ESRGAN)','기본 시작값. AI로 확대하지만 중간 처리는 8비트입니다.'),
        ('일반 고품질 (Lanczos)','AI 추론 없이 크기를 늘립니다. 엔진 문제 확인이나 단순 확대에 사용합니다.'),
        ('고정밀 AI (16비트 SDR)','높은 정밀도의 중간 프레임 사용. 고정밀 엔진이 필요하며 특히 CPU에서는 오래 걸릴 수 있습니다.'),
        ('고정밀 AI 고속 (NVIDIA FP16)','NVIDIA에서 FP16 연산. 높은 정밀도 프레임·10비트 출력 경로를 사용하며 임시 PNG 용량이 커질 수 있습니다.'),
        ('고정밀 AI 스트리밍 고속','NVIDIA FP16, PNG 프레임 저장 없이 처리. 10비트 출력 경로를 사용하며 이어하기 캐시는 지원하지 않습니다.')],[34,66])+
    p('고속·스트리밍 방식에서는 노이즈 제거와 RIFE 보간을 끈 상태로 사용합니다. FP16은 AI 계산 정밀도를 뜻하며 “16비트 영상 파일”이라는 뜻은 아닙니다.','small')+
    table(['출력','어울리는 용도'],[
        ('MOV Apple ProRes 422 LT','편집용 10비트 4:2:2 · CPU 인코딩. 압축 품질 적용: 고화질(기본, 가는 선·암부 우선) / 균형 / 작은 용량. 비트레이트 유지 해제·최소 0 잠금. 용량은 장면에 따라 달라집니다.'),
        ('MP4 H.264','호환성을 우선할 때. 전송·일반 재생용으로 선택하기 쉽습니다.'),
        ('MP4 또는 MKV H.265','용량을 줄이는 압축 방식. 재생 기기가 지원하는지 확인합니다. 10비트 항목은 별도로 고릅니다.')],[34,66])+
    note('<b>일반 AI → ProRes를 선택해도 원본 10비트 계조가 복원되지는 않습니다.</b><br>일반 AI의 중간 8비트 제한과 최종 ProRes 파일의 10비트 형식은 서로 다른 문제입니다.')+
    h('비트레이트 옵션은 언제 쓰나요')+
    p('처음에는 기본값인 유지 체크 해제·최소 Mbps 0으로 비교하세요. ProRes를 선택하면 자동으로 해제·잠금됩니다. MP4/MKV 업스케일에서는 유지 옵션을 다시 선택할 수 있고, 최소 0은 원본 비트레이트를 기준으로 삼습니다. 높은 비트레이트를 강제해도 무손실이나 디테일 복원을 보장하지는 않습니다.')+
    p('ProRes LT는 무손실이 아니며 같은 형식이어도 인코더·장면에 따라 용량이 달라집니다. 다빈치와 같은 크기를 보장하지 않습니다. MP4와 MKV는 파일을 담는 그릇입니다. 같은 코덱과 설정이면 확장자만으로 화질이나 처리 속도를 판단하기 어렵습니다.','small'), 'formats')

page('이미지를 확대하고 투명 배경 고르기',
    steps(['<b>이미지 업스케일</b> 탭에서 <b>파일 선택</b> 또는 <b>폴더 선택</b>을 누릅니다. 이미지 한 개·여러 이미지 또는 이미지 폴더를 본창에 드래그해도 됩니다.',
        '<b>출력</b>에 새 파일 이름 또는 결과 폴더를 지정합니다. 폴더 일괄 작업은 원본 폴더와 결과 폴더를 분리하면 관리하기 쉽습니다.',
        '이미지 종류를 확인하고 2배부터 시험합니다. 애니메이션·일러스트는 해당 종류를 선택합니다.',
        '출력 형식과 원본 보존을 확인하고 <b>처리 시작</b>을 누릅니다. 결과를 비교한 후 폴더 전체에 적용하세요.'])+
    h('PNG라고 모두 투명한 것은 아닙니다')+
    table(['출력 메뉴','동작'],[
        ('PNG (알파 없음/무손실)','기본값. 투명 영역을 흰색으로 합성하고 알파를 제거한 뒤 처리합니다.'),
        ('PNG (투명도/무손실)','투명도를 유지해야 하는 그림·로고에 선택합니다.'),
        ('WebP','투명도 저장을 지원합니다. PNG와 저장 방식이 다릅니다.'),
        ('JPG','투명도를 저장하지 못해 흰 배경에 합성합니다. 압축 손실이 발생할 수 있습니다.')],[40,60])+
    note('<b>무손실 PNG는 저장 압축의 성질입니다.</b><br>AI 확대·노이즈 제거·알파 합성·8비트 변환을 거친 이미지가 원본과 같은 픽셀이라는 뜻은 아닙니다.')+
    h('가는 선이 뭉개질 때')+
    ul(['노이즈 제거를 끄고 이미지 종류가 맞는지 확인합니다.',
        '<b>원본 보존</b>은 AI 결과에 원본을 단순 확대한 이미지를 섞습니다. 70%는 원본 형태를 많이 남기지만 원본 노이즈도 함께 남을 수 있습니다.',
        '같은 출력 이름이 이미 있으면 기본적으로 건너뜁니다. 설정을 바꿔 다시 만들 때는 새 출력 이름/폴더를 쓰거나 <b>기존 결과 덮어쓰기</b>를 선택합니다.'])+
    p('이미지 파일이나 폴더를 EXE 아이콘 위에 끌어놓아 입력을 열 수도 있습니다.','small'), 'image')

page('영상의 얼룩과 발광부 노이즈 줄이기',
    p('<b>영상 노이즈 제거</b>는 해상도와 FPS를 유지하면서 화면을 정리합니다. 확대가 목적이 아니라면 이 탭만 사용하세요.')+
    steps(['입력 영상과 출력 파일을 정합니다. 이 탭을 고르고 영상 한 개를 본창에 드래그해도 됩니다. 시작 기본값은 제거 강도 <b>균형</b>, 출력 <b>MOV Apple ProRes 422 LT</b>입니다. 비트레이트 유지는 해제·잠금/최소 0으로 맞춰집니다.',
        '아래 표를 보고 일반 정리·암부·발광부·통합 중 처리할 내용을 고릅니다.',
        '발광부를 처리한다면 <b>발광 색상</b>을 맞춥니다. 필터 장치와 출력 코덱을 확인합니다.',
        '처리 후 원본과 비교합니다. 선이 너무 부드러워지면 강도를 줄이거나 원본 유지 비율을 높여 시험합니다.'])+
    table(['화면 상태','선택할 처리'],[
        ('전체적으로 작은 얼룩·압축 노이즈','특수 모드 체크 없이 일반 제거 강도로 시작'),
        ('어두운 옷이나 배경의 넓은 얼룩','암부 얼룩 완화'),
        ('빛 번짐·밝은 영역의 갈라지는 무늬','발광부 갈라짐 완화 + 발광 색상'),
        ('암부와 발광부를 함께 정리','통합 완화'),
        ('효과 없이 파일 형식만 바꾸기','제거 강도: 처리 안 함 (형식 변환만)')],[47,53])+
    p('체크하면 <b>암부는 CPU, 발광부·통합은 NVIDIA GPU</b>로 자동 전환됩니다. 세 모드를 모두 끄면 CPU입니다. 선택 후 필터 장치는 수동 변경할 수 있으며 하드웨어 인코딩 체크는 유지됩니다. 암부·발광부·통합은 하나씩 선택하므로 두 영역을 함께 정리할 때는 <b>통합 완화</b>를 고릅니다. 암부·발광부 모드는 SDR 영상용입니다. 영상에도 가는 선 보호 0~8 px(기본 2 px)를 적용할 수 있습니다. CPU/NVIDIA 필터 공통이며 선 마스크와 16비트 합성은 CPU, 형식만 변환 시 적용하지 않습니다.')+
    h('GPU 필터와 하드웨어 인코딩은 별개입니다')+
    table(['설정','담당하는 작업'],[
        ('필터 처리 장치','노이즈를 계산하는 장치. NVIDIA CUDA는 고정밀 엔진 설치가 필요합니다. CPU와 GPU 알고리즘이 달라 결과와 속도가 같지 않습니다.'),
        ('NVIDIA 하드웨어 인코딩','처리한 영상을 마지막 파일로 압축하는 장치. 필터 계산을 GPU로 바꾸는 옵션이 아닙니다. ProRes는 CPU 인코딩입니다.')],[35,65])+
    note('발광 색상은 청색·시안, 적색·주황, 황색·금색, 보라·자홍, 흰색·전체 중 선택합니다. 따뜻한 색이나 전체 밝기를 고르면 피부·조명도 대상이 될 수 있으므로 비교하세요. 완전 제거보다 필요한 만큼 완화하는 기능입니다.'), 'clean-video')

page('이미지 노이즈를 줄이고 작업 순서 정하기',
    steps(['<b>이미지 노이즈 제거</b>에서 이미지 한 장·여러 이미지 또는 폴더를 선택합니다. 이 탭에 이미지 한 개·여러 이미지 또는 이미지 폴더를 드래그해도 됩니다.',
        '출력 파일/폴더를 정합니다. 원본 크기는 유지됩니다.',
        '처음에는 <b>제거 강도 강하게</b>·가는 선 보호 <b>2 px</b>(기본값), <b>저장 품질 최고 품질</b>로 시험합니다.',
        'NVIDIA GPU (Vulkan) 또는 CPU를 고릅니다. 노이즈 필터는 선택 장치, 채도·밝기 영역 계산과 합성은 CPU에서 처리합니다. 추가 모델은 필요 없습니다.',
        '<b>채도 영역</b>과 <b>밝기 영역</b>을 체크하세요. 여러 개를 고를 수 있으며 두 그룹의 교집합에 적용합니다. 모두 체크하면 전체입니다. 가는 선을 살리려면 <b>가는 선 보호 굵기</b>에서 원본 1~3 px부터 비교하세요.'])+
    h('세 기능의 역할을 구분하세요')+
    table(['기능','크기','하는 일'],[
        ('업스케일','선택한 2배 또는 4배','이미지를 확대하고 AI 결과를 만듭니다.'),
        ('노이즈 제거','원본 크기 유지','얼룩과 노이즈를 줄입니다.'),
        ('생성용 이미지 보정','원본 크기 유지','밝기·감마·색을 조절합니다. 노이즈 제거 자체는 아닙니다.')],[28,28,44])+
    h('노이즈 제거와 확대를 모두 해야 한다면')+
    p('먼저 원본 한 장이나 짧은 시험 영상으로 <b>약한 노이즈 제거 → 업스케일</b> 순서를 비교해 보세요. 작은 크기에서 먼저 정리하면 확대된 노이즈까지 처리하는 부담을 줄일 수 있습니다. 가는 선이나 작은 장신구가 중요하다면 제거 강도를 낮추고, 확대 후 남은 문제를 따로 완화하는 방법도 비교합니다.')+
    note('<b>강하게 할수록 디테일도 흐려질 수 있습니다.</b><br>각 그룹에서 최소 한 개를 선택합니다. 예: 저채도+어두움은 어둡고 채도가 낮은 영역에만 적용합니다. 채도 기준 25/65%, 밝기 기준 25/70%, 경계 ±5%p는 부드럽게 처리합니다. 선택 밖은 원본 그대로입니다. 가는 선 보호는 원본 1~8 px 기준이며 기본은 2 px입니다. 흐릿하거나 끊어진 선은 놓칠 수 있고, 켜면 CPU 계산이 늘어납니다.')+
    h('결과 파일이 바뀌지 않는 것처럼 보이나요')+
    p('이미지 일괄 처리는 기존 결과 덮어쓰기를 끄면 이미 생성한 파일을 건너뜁니다. 옵션을 바꾸고 비교할 때는 <code>test_weak</code>, <code>test_strong</code>처럼 출력 폴더를 나누세요. PNG/WebP의 투명도와 JPG의 흰 배경 합성도 확인합니다.'), 'clean-image')

page('생성용 이미지의 밝기와 색 보정하기',
    p('Seedance 등에 넣을 첫·끝 프레임을 준비하거나 그림·사진의 밝기와 색을 조절할 때 사용합니다. 파일 크기를 늘리는 업스케일과는 다른 기능입니다.')+
    image('manual_preparation.png','큰 실시간 미리보기 예시. 왼쪽은 수치와 프리셋, 오른쪽은 원본과 보정 비교입니다.','prep-shot')+
    steps(['<b>생성용 이미지 보정</b> 탭에서 입력 이미지와 출력 위치를 고릅니다. 이미지 한 개·여러 이미지 또는 이미지 폴더를 본창에 드래그해도 됩니다.',
        '<b>큰 실시간 미리보기 / 슬라이더 보정</b>을 눌러 큰 창을 엽니다.',
        '왼쪽의 수치를 입력하거나 슬라이더를 움직입니다. 자동으로 갱신됩니다.',
        '원본·보정을 Tab으로 번갈아 보거나 노란 경계를 드래그합니다.',
        '이미지를 만들려면 <b>현재 값으로 저장 / 폴더 일괄 처리</b> 또는 본창의 <b>처리 시작</b>을 누릅니다.'])+
    note('<b>보기 조작</b> 휠: 확대·축소 / 확대 후 드래그: 이동 / 휠 버튼: 창 맞춤 / Tab: 원본·보정 전환 / F11: 전체 화면. Tab과 보정값 변경 시 배율·위치는 유지됩니다.')+
    p('미리보기는 긴 변 최대 2048px의 빠른 8비트 근사 화면입니다. 실제 저장은 원본 크기와 선택한 형식으로 처리하며 PNG 16비트도 지원합니다. HDR·광색역·다른 ICC 프로파일 이미지는 먼저 sRGB/SDR로 준비하세요.','small'), 'prepare')

page('이미지 보정 수치 읽는 법',
    p('입력 중 숫자가 완성되지 않거나 범위를 벗어나면 안내가 나오고 마지막 유효 미리보기를 유지합니다. 예를 들어 감마에 <code>-</code>만 입력한 상태에서는 새 보정이 적용되지 않습니다.')+
    table(['항목','범위와 기본값','조절 방향'],[
        ('노출','-3~3 EV / 0','양수는 전체를 밝게, 음수는 어둡게.'),
        ('명도','-100~100 / 0','전체 밝기를 올리거나 내립니다.'),
        ('대비','-100~100 / 0','양수는 밝고 어두운 차이를 키우고 음수는 줄입니다.'),
        ('감마','0.2~3 / 1','1보다 크면 중간톤을 밝게, 작으면 어둡게.'),
        ('하이라이트','-100~100 / 0','주로 밝은 영역을 조절합니다.'),
        ('그림자','-100~100 / 0','주로 어두운 영역을 조절합니다.'),
        ('흰색','-100~100 / 0','흰색에 가까운 영역을 조절합니다.'),
        ('검정','-100~100 / 0','검정에 가까운 영역을 조절합니다.'),
        ('채도','0~200% / 100%','100은 원본, 110·120은 색을 더 진하게, 0은 무채색.'),
        ('색온도','-100~100 / 0','음수는 차갑게, 양수는 따뜻하게. Kelvin 수치는 아닙니다.'),
        ('틴트','-100~100 / 0','음수는 초록 쪽, 양수는 자홍 쪽.'),
        ('생성용 암부 올림','0~30% / 8%','어두운 영역을 완만하게 올립니다. 기존 보통은 8%.')],[25,29,46])+
    h('기본값과 원본값은 다릅니다')+
    p('<b>기본값</b>은 생성용 암부 올림 8%와 채도 100%, 나머지 중립입니다. <b>원본값</b>은 암부 올림까지 0으로 만들어 모든 보정을 끕니다. 휠 버튼의 창 맞춤은 화면 보기만 초기화하며 이 보정값은 바꾸지 않습니다.')+
    note('<b>작게 바꾸고 비교하세요.</b><br>예를 들어 감마 1.05, 하이라이트 -10, 채도 110%처럼 한 항목씩 시험할 수 있습니다. 이 숫자는 정답이나 생성 노이즈 방지 보장이 아닙니다. 이미 날아간 밝은 디테일이나 없는 암부 정보를 복원하는 기능도 아닙니다.'), 'tone')

page('첫 프레임과 끝 프레임에 같은 값 적용하기',
    p('<b>프리셋 저장은 숫자 저장입니다.</b> 프리셋만 저장해도 보정된 이미지가 생성되는 것은 아닙니다. 이미지마다 출력 위치를 정하고 이미지 저장/처리를 실행해야 합니다.')+
    '<div class="two"><div>'+image('manual_presets.png','본창과 큰 미리보기에서 같은 프리셋 목록을 사용합니다.','preset-shot')+'</div><div>'+
    steps(['첫 이미지를 열고 원하는 보정값을 만듭니다.',
        '프리셋 이름에 <b>S082 밤 장면</b>처럼 알아보기 쉬운 이름을 씁니다.',
        '<b>저장 / 갱신</b>을 누릅니다. 노출·감마·채도 등 12개 값이 모두 저장됩니다.',
        '첫 이미지를 실제 보정 파일로 저장합니다.'])+'</div></div>'+
    steps(['끝 이미지를 선택하거나 큰 보정 창에 끌어넣습니다. 새 파일은 창 맞춤으로 돌아가고 보정값은 유지됩니다.',
        '필요하면 목록에서 <b>S082 밤 장면</b>을 선택한 뒤 <b>불러오기</b>를 눌러 저장했던 값과 맞춥니다.',
        '끝 이미지의 출력 파일 이름을 확인하고 이미지 저장/처리를 실행합니다.'])+
    h('이름과 불러오기를 기억하세요')+
    ul(['같은 이름으로 <b>저장 / 갱신</b>하면 기존 프리셋을 수정합니다. 프로그램을 다시 실행해도 목록은 남습니다.',
        '목록에서 이름만 선택하는 것으로 적용되지는 않습니다. <b>불러오기</b>를 누릅니다.',
        '불러오기는 보정값만 바꿉니다. 입력·출력 경로, 출력 형식, 덮어쓰기와 현재 확대·이동 위치는 바꾸지 않습니다.'])+
    h('다른 컴퓨터로 옮기기')+
    p('<b>JSON 내보내기</b>로 현재 보정값을 파일에 저장합니다. 다른 PC에서 <b>JSON 가져오기</b>를 누르면 목록에 추가하면서 적용합니다. 이름이 겹치면 “(2)” 같은 새 이름을 붙여 기존 프리셋을 보존합니다. JSON은 이미지가 아니라 보정값 파일입니다.')+
    p('같은 프리셋은 같은 수식을 적용하지만 서로 다른 원본의 밝기·색까지 자동으로 같게 맞추는 것은 아닙니다.','small'), 'presets')

page('원본과 결과를 같은 위치에서 비교하기',
    steps(['본창의 <b>원본·결과 비교</b> 탭을 엽니다. 작업 완료 후에는 원본과 첫 새 결과의 경로가 자동으로 채워질 수 있습니다.',
        '<b>A 원본</b>과 <b>B 변환 결과</b>를 확인합니다. 두 파일을 비교 탭에 드래그하거나 각 입력칸에 한 개씩 놓아도 됩니다. 영상끼리 또는 이미지끼리 선택합니다.',
        '<b>비교 창 열기</b>를 누르고 비교 모드를 고릅니다. 처음에는 세로 슬라이더가 편합니다.',
        '같은 시각의 얼굴·가는 선·암부·발광부를 확인합니다. 휠로 확대하고 Tab으로 A/B를 바꾸면 차이를 찾기 쉽습니다.'])+
    '<div class="wipe-demo"><span>A 원본</span><span>B 결과</span><i></i></div>'+
    p('노란 경계는 비교 비율입니다. 화면을 확대했다면 경계 근처는 비율 조절, 그 밖의 영역 드래그는 화면 이동에 사용합니다.','small')+
    table(['모드','볼 수 있는 것'],[
        ('좌우 / 상하 나란히','두 화면을 옆이나 위아래로 함께 봅니다.'),
        ('세로 / 가로 슬라이더','경계 한쪽은 A, 다른 쪽은 B입니다.'),
        ('겹치기','B의 불투명도를 바꿔 윤곽 차이를 봅니다.'),
        ('차이 강조 ×4','픽셀 차이를 강조합니다. 더 밝다고 무조건 나쁜 결과는 아닙니다.'),
        ('번갈아 보기','0.5초 간격으로 A/B를 번갈아 표시합니다.'),
        ('단독 보기 (A/B)','버튼 또는 Tab으로 A와 B를 전환합니다. 배율·위치·재생 시각을 유지합니다.')],[32,68])+
    note('영상 비교는 <b>무음</b>입니다. 비교 창에서 소리가 안 나도 결과 파일의 오디오가 삭제됐다는 뜻은 아닙니다. 두 영상의 타이밍이 어긋나면 <b>결과 B 시차</b>를 조절합니다. B = A + 시차이므로 A 1초와 B 1.2초를 맞추려면 +0.2초를 사용합니다.')+
    p('기본 GPU 비교는 자동/8비트/10비트/16F 출력을 고를 수 있습니다. 실제 10비트 모니터 표시는 Windows·그래픽 드라이버·케이블·모니터 지원이 필요합니다. 16F는 처리 버퍼 정밀도이며 모니터가 16비트로 표시된다는 뜻이 아닙니다.','small'), 'compare')

page('비교할 구간과 단축키 사용하기',
    h('보고 싶은 구간만 반복하기')+
    steps(['시작하고 싶은 프레임에서 <b>현재 → IN</b> 또는 <b>I</b>를 누릅니다.',
        '마지막으로 보고 싶은 프레임에서 <b>현재 → OUT</b> 또는 <b>O</b>를 누릅니다.',
        '타임라인의 초록 IN·주황 OUT 손잡이를 드래그해 조절할 수도 있습니다. 마우스를 놓으면 적용됩니다.',
        '<b>구간 반복</b>을 켜고 재생합니다. 끄면 마지막 포함 프레임에서 멈춥니다. <b>전체 구간</b>으로 제한을 해제합니다.'])+
    '<div class="timeline"><b class="in">IN 시작</b><b class="out">OUT 끝</b><div class="bar"><div></div></div></div>'+
    p('시각은 초, MM:SS.mmm, HH:MM:SS.mmm로 입력할 수 있습니다. IN은 포함, OUT은 미포함이며 현재→OUT은 현재 프레임까지 포함하도록 다음 경계를 잡습니다. I/O는 숫자 입력칸 밖에서 사용하세요.','small')+
    note('<b>구간 지정은 비교 재생 전용입니다.</b> 원본을 자르거나 업스케일·노이즈 제거의 출력 구간을 바꾸지 않습니다.')+
    '<div class="two"><div>'+h('원본·결과 비교 창')+table(['키 / 동작','기능'],[
        ('Space','재생 / 일시정지'),('← / →','이전 / 다음 1프레임'),('Tab','A/B 단독 보기 전환'),
        ('I / O','IN / OUT 지정'),('휠','커서 기준 확대 / 축소'),('확대 후 드래그','화면 이동'),('휠 버튼','창 맞춤 초기화'),('F11 / Esc','전체 화면 / 해제')],[45,55])+'</div><div>'+h('이미지 보정 미리보기')+table(['키 / 동작','기능'],[
        ('Tab','원본 / 보정 전환'),('휠','커서 기준 확대 / 축소'),('확대 후 드래그','화면 이동'),('노란 경계 드래그','원본·보정 비율 조절'),('휠 버튼','창 맞춤 초기화'),('F11 / Esc','전체 화면 / 해제')],[45,55])+p('이 창은 정지 이미지 보정용입니다. Space 재생이나 I/O 구간 지정은 사용하지 않습니다.','small')+'</div></div>', 'keys')

page('결과가 예상과 다를 때 확인하기',
    table(['상황','먼저 확인할 것'],[
        ('실행 파일을 옮긴 뒤 실행 안 됨','EXE만 옮겼다면 포터블 폴더 전체를 다시 복사합니다. 압축 해제와 파일 누락을 확인합니다.'),
        ('AI 엔진 없음 / GPU 오류','상단 엔진 상태와 그래픽 드라이버 확인. 고정밀 기능은 별도 엔진이 필요합니다. 기본 AI 문제와 CUDA 엔진 문제를 구분하세요.'),
        ('GPU인데 별로 빠르지 않음','AI 계산·노이즈 필터·최종 압축은 별개입니다. 디스크 입출력·CPU 작업이 병목일 수도 있고 ProRes 인코딩은 CPU입니다.'),
        ('가는 장신구나 머리카락이 뭉개짐','종류가 맞는지 확인하고 노이즈 제거를 끕니다. 2배·원본 보존을 비교하세요. 압축 품질만 올려도 AI가 바꾼 형태는 복구되지 않습니다.'),
        ('투명 이미지에 흰 배경이 생김','기본 PNG는 알파 없음입니다. 투명도가 필요하면 PNG (투명도/무손실) 또는 WebP를 고릅니다.'),
        ('ProRes에서 비트레이트 옵션 잠김','정상 동작입니다. ProRes 422 LT와 선택한 압축 품질로 저장하며 비트레이트 유지 해제·최소 0으로 고정됩니다.'),
        ('결과 비트레이트가 더 낮음','압축 방식과 화면 복잡도에 따라 달라집니다. 필요 시 MP4/MKV 업스케일의 유지 옵션을 사용하되 화질은 A/B로 판단합니다.'),
        ('옵션을 바꿔도 파일이 그대로임','기존 결과가 있어 건너뛰었는지 로그를 봅니다. 새 이름/폴더를 사용하거나 기존 결과 덮어쓰기를 선택합니다.'),
        ('비교 재생에 소리가 없음','비교 창은 무음입니다. 일반 영상 플레이어에서 결과 파일의 소리를 확인합니다.'),
        ('보정값 저장했는데 이미지가 없음','프리셋 저장은 수치 저장입니다. 현재 값으로 저장 / 폴더 일괄 처리 또는 처리 시작을 눌러 이미지 파일을 만듭니다.'),
        ('미리보기와 저장본에 미세한 차이','보정 미리보기는 축소된 8비트 근사입니다. 저장본과 정밀 계조를 판정하려면 비교 창의 정밀도와 모니터 조건을 함께 확인하세요.'),
        ('처리가 멈춘 듯하거나 용량 부족','하단 로그와 남은 공간을 확인합니다. 준비·추출·AI·인코딩 비용이 달라 진행률/완료 예상 시각은 일정하지 않습니다.')],[31,69])+
    note('<b>중지 후 항상 이어지는 것은 아닙니다.</b><br>이어하기 캐시 보존을 켜고 동일 설정으로 다시 실행할 때 사용할 수 있는 캐시가 있어야 합니다. 기본은 보존 끔이며 스트리밍 고속은 이어하기를 지원하지 않습니다. 캐시 정리 시 모델과 프리셋 파일까지 삭제하지 않도록 구분하세요.'), 'trouble')

page('다른 컴퓨터로 옮기고 핵심 용어 익히기',
    h('옮길 때 필요한 것')+
    steps(['프로그램을 종료하고 <b>포터블 폴더 전체</b>를 복사합니다. tools, ffmpeg, DLL, third_party 등을 함께 둡니다.',
        '원본과 결과 파일은 필요한 것만 별도로 복사합니다. 새 PC에서는 파일 선택으로 새 경로를 지정합니다. 사용자 계정명이나 Documents 경로가 달라도 다시 선택하면 됩니다.',
        '보정 프리셋은 기존 PC에서 <b>JSON 내보내기</b> 후 새 PC에서 <b>JSON 가져오기</b>를 사용합니다.',
        '고정밀 AI·CUDA 필터를 쓴다면 새 PC에도 고정밀 엔진을 설치합니다. 별도 엔진·캐시는 포터블 ZIP에 모두 포함되는 것이 아닙니다.'])+
    p('기본 앱 데이터는 <code>%LOCALAPPDATA%\\VideoUpscalerAI</code>에 있습니다. 비영문 계정에서는 <code>%PUBLIC%\\VideoUpscalerAI</code>를 쓸 수 있고 별도 데이터 경로 설정이 있으면 그 위치를 사용합니다. 사용자 보정 프리셋 목록은 그 안의 <code>preparation_presets.json</code>입니다.','small')+
    h('이 용어만 알면 메뉴를 읽기 쉽습니다')+
    table(['용어','쉬운 뜻'],[
        ('업스케일','가로·세로 픽셀 수를 늘리는 작업. 2배는 픽셀 수가 4배입니다.'),
        ('노이즈 / 밴딩','얼룩·자글거림 / 부드러운 색 변화가 띠나 계단처럼 나뉜 현상.'),
        ('원본 보존 / 원본 유지','처리 결과에 원본을 일정 비율 섞는 옵션. 원본 노이즈도 섞일 수 있습니다.'),
        ('코덱 / MP4 MOV MKV','압축 방법 / 그 영상과 소리를 담는 파일 형식.'),
        ('비트레이트 Mbps','초당 저장되는 데이터 양. 높다고 무조건 좋은 AI 결과는 아닙니다.'),
        ('8비트 / 10비트','색 채널의 계조 단계 수. 처리 중 잃은 단계를 파일 형식만으로 복구할 수는 없습니다.'),
        ('알파','투명도 정보. 알파 없음은 투명 배경을 보존하지 않습니다.'),
        ('RIFE / FPS','프레임 사이를 보간하는 기능 / 초당 프레임 수. 기본 RIFE는 끔입니다.'),
        ('CPU GPU NVENC','일반 계산 장치 / 그래픽 계산 장치 / NVIDIA 최종 영상 압축 기능.'),
        ('프리셋','다시 쓰기 위해 이름을 붙여 저장한 보정값 묶음. 이미지 파일 자체는 아닙니다.')],[31,69])+
    note('<b>작업 전 마지막 확인</b><br>올바른 탭인가요? → 입력과 출력이 다른가요? → 짧게 시험했나요? → 원본과 결과를 비교했나요? → 첫·끝 프레임에 같은 프리셋을 썼나요?'), 'move')

CSS='''
@page {size:A4;margin:0} *{box-sizing:border-box} html{scroll-behavior:smooth} body{margin:0;background:#e7e9ec;color:#15191e;font-family:"Malgun Gothic","Noto Sans KR",sans-serif;font-size:10.5pt;line-height:1.58}
.page{width:210mm;height:297mm;padding:14mm 17mm 17mm;margin:10mm auto;background:white;position:relative;box-shadow:0 2px 18px #0002;page-break-after:always;break-after:page}
header{font-size:8.4pt;letter-spacing:.02em;color:#516172;display:flex;justify-content:space-between;margin-bottom:6mm;border-bottom:1px solid #d8dfe6;padding-bottom:2mm}
h1,h2,h3{color:#000;line-height:1.3}h1{font-size:24pt;margin:0 0 5mm;letter-spacing:-.04em}h2{font-size:20pt;margin:0 0 5mm;letter-spacing:-.03em}h3{font-size:12pt;margin:5mm 0 2mm}p{margin:0 0 3mm}ul,ol{margin:2mm 0 4mm;padding-left:5mm}li{padding-left:1mm;margin-bottom:2mm}.steps li{padding-bottom:1mm}b,strong{font-weight:700}code{font-family:"Consolas","Malgun Gothic",monospace;font-size:9.3pt;background:#f0f3f6;padding:.2mm .7mm;overflow-wrap:anywhere}
table{width:100%;border-collapse:collapse;margin:3mm 0 4mm;table-layout:fixed;font-size:9.8pt;line-height:1.5}th{background:#eaf0f5;text-align:left;font-weight:700;color:#172b3d}th,td{padding:2.1mm 2.4mm;border-bottom:1px solid #dbe2e9;vertical-align:top;word-break:keep-all;overflow-wrap:anywhere}tr{break-inside:avoid}tbody tr:nth-child(even){background:#f8fafb}
aside{background:#eef4f8;border-left:3px solid #477690;padding:3mm 4mm;margin:4mm 0;font-size:10pt;line-height:1.6}.small,figcaption{font-size:8.7pt;color:#536170;line-height:1.6}.two{display:grid;grid-template-columns:1fr 1fr;gap:5mm}.two table{font-size:9.1pt}.two h3{margin-top:3mm}.toc{display:grid;grid-template-columns:1fr 1fr;column-gap:7mm;margin-top:2mm}.toc a{display:flex;justify-content:space-between;gap:3mm;color:#1d4d70;text-decoration:none;font-size:9.7pt;border-bottom:1px solid #e8edf1;padding:1.7mm 0}
figure{margin:3mm 0}figure img{display:block;max-width:100%;width:100%;object-fit:contain;border:1px solid #d6dce3}.video-shot img{max-height:112mm}.prep-shot img{max-height:118mm}.preset-shot img{max-height:70mm}figcaption{margin-top:1.5mm}
footer{position:absolute;bottom:8mm;left:17mm;right:17mm;display:flex;justify-content:space-between;border-top:1px solid #dbe2e9;padding-top:2mm;font-size:8pt;color:#647180}.wipe-demo{height:28mm;background:linear-gradient(90deg,#253951 0%,#253951 50%,#426884 50%,#426884 100%);display:flex;color:white;position:relative;margin:4mm 0}.wipe-demo span{width:50%;display:grid;place-items:center;font-weight:700}.wipe-demo i{width:3px;background:#f5cc4d;position:absolute;left:50%;top:0;bottom:0}.timeline{height:18mm;position:relative;margin:3mm 0}.timeline .bar{position:absolute;top:8mm;height:5mm;background:#dce3e9;width:100%;border-radius:1mm}.timeline .bar div{position:absolute;left:20%;width:55%;height:100%;background:#517f92}.timeline b{position:absolute;font-size:9pt}.timeline .in{left:19%;color:#126244}.timeline .out{left:71%;color:#935411}
.screen-nav{position:fixed;top:8px;left:8px;z-index:10;background:#172b3d;color:white;padding:8px 12px;border-radius:4px;font-size:12px;text-decoration:none}
@media print{body{background:white}.page{margin:0;box-shadow:none}.page:last-child{break-after:auto;page-break-after:auto}.screen-nav{display:none}a{color:inherit}*{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
'''

html='<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>AI 영상 클린 업스케일러 처음 사용자 매뉴얼</title><style>'+CSS+'</style></head><body><a class="screen-nav" href="#start">목차로</a>'
for index,(title,body,slug) in enumerate(pages,1):
    tag='h1' if index==1 else 'h2'
    html+=f'<section class="page" id="{slug}"><header><span>AI 영상 클린·업스케일러</span><span>처음 사용자 매뉴얼 · 2026.12.03</span></header><main><{tag}>{title}</{tag}>{body}</main><footer><span>입력 선택 → 출력 지정 → 처리 → 비교</span><span>{index} / {len(pages)}</span></footer></section>'
html+='</body></html>'
(ROOT/'USER_MANUAL_KO.html').write_text(html,encoding='utf-8')
print(f'Wrote {len(pages)} pages: {ROOT / "USER_MANUAL_KO.html"}')
