"""청약캘린더의 '청년·공공임대' 목록을 만든다.
마이홈(국토부)과 서울시 청년안심주택의 공개 공고만 모아 rent.json을 새로 쓰고 GitHub에 올린다.
수집이 이상하면(건수 급감·형식 오류) 기존 rent.json을 그대로 둔다.
사용: python update.py [--no-push]
"""
import datetime as dt, json, os, re, subprocess, sys, traceback

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT, CACHE, LOG, OKFILE = (os.path.join(ROOT, n) for n in ('rent.json', 'cache.json', 'update.log', 'last_ok.txt'))
MY = 'https://www.myhome.go.kr/hws/portal/sch/'
SOCO = 'https://soco.seoul.go.kr/youth/bbs/BMSR00015/list.do?menuNo=400008'
TODAY = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=9)).date().isoformat()
SIDO = {'서울특별시': '서울', '부산광역시': '부산', '대구광역시': '대구', '인천광역시': '인천', '광주광역시': '광주', '대전광역시': '대전', '울산광역시': '울산',
        '세종특별자치시': '세종', '경기도': '경기', '강원특별자치도': '강원', '충청북도': '충북', '충청남도': '충남', '전북특별자치도': '전북', '전라남도': '전남',
        '경상북도': '경북', '경상남도': '경남', '제주특별자치도': '제주', '전남광주통합특별시': '전남광주'}
SKIP_AGENCY = {'경상북도개발공사'}  # 접수기간 칸에 실제 신청일이 아닌 전체 기간을 적는 기관


def log(msg):
    line = dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S ') + msg
    print(line)
    with open(LOG, 'a', encoding='utf-8') as f: f.write(line + '\n')


def read(path, default):
    try:
        with open(path, encoding='utf-8') as f: return json.load(f)
    except (OSError, ValueError): return default


def clean_title(t):
    t = re.sub(r'\s+', ' ', t or '').strip()
    t = re.sub(r'\s*[(\[][^()\[\]]*\d{2,4}\.\s?\d{1,2}\.\s?\d{1,2}[^()\[\]]*[)\]]|^\d{4}\.\d{1,2}\.\d{1,2}\.\s*', '', t).strip()
    return re.sub(r'[<>&]', ' ', t)[:120]


def windows(text):
    i = text.find('당첨자 발표일')
    seg = re.sub(r'^모집공고일 \d{4}년 \d\d월 \d\d일', '', text[:i] if i >= 0 else text)
    found = sorted({('-'.join(m[:3]), '-'.join(m[3:])) for m in re.findall(r'(\d{4})년 (\d\d)월 (\d\d)일 ~ (\d{4})년 (\d\d)월 (\d\d)일', seg)})
    out = []
    for a, b in found:
        dt.date.fromisoformat(a); dt.date.fromisoformat(b)
        if b < a: continue
        if out and a <= str(dt.date.fromisoformat(out[-1][1]) + dt.timedelta(1)): out[-1][1] = max(b, out[-1][1])
        else: out.append([a, b])
    return out


def myhome(p, cache):
    p.goto(MY + 'selectRsdtRcritNtcView.do', timeout=60000); p.wait_for_timeout(3000)
    p.evaluate("""()=>{window.__c=[];jQuery(document).ajaxComplete((e,x,s)=>{if(/selectRsdtRcritNtcList/.test(s.url))window.__c.push(JSON.parse(x.responseText))});document.querySelector('input[name=srchPrgrStts][value="1"]').checked=true;}""")
    rows, page = {}, 1
    while page <= 60:
        p.evaluate('n=>fnSearch(n)', page)
        p.wait_for_function('n=>window.__c.length>=n', arg=page, timeout=30000); p.wait_for_timeout(800)
        r = p.evaluate('window.__c[window.__c.length-1]')
        for o in r['resultList']: rows[o['pblancId']] = o
        total = int(r['resultCnt'])
        if not r['resultList'] or len(rows) >= total: break
        page += 1
    if len(rows) < total * 0.9: raise RuntimeError(f'마이홈 목록이 덜 왔습니다 {len(rows)}/{total}')
    items, fresh = [], {}
    for k, o in rows.items():
        if o['suplyInsttNm'] in SKIP_AGENCY or not re.fullmatch(r'\d+', k): continue
        stamp = o.get('lastUpdtDt') or ''
        c = cache.get(k)
        if not c or c['s'] != stamp:
            text = p.evaluate("""async id=>{const r=await fetch('/hws/portal/sch/selectRsdtRcritNtcDetailView.do?pblancId='+id);if(!r.ok)throw new Error(r.status);const d=new DOMParser().parseFromString(await r.text(),'text/html');d.querySelectorAll('script,style').forEach(e=>e.remove());const s=d.body.textContent.replace(/\\s+/g,' ');const i=s.lastIndexOf('모집공고일');return i<0?'':s.slice(i,i+3000)}""", k)
            c = {'s': stamp, 'w': windows(text)}; p.wait_for_timeout(300)
        fresh[k] = c
        if not c['w'] or c['w'][-1][1] < TODAY: continue
        sd = o['brtcCodeNm'] or o['mhshldBrtcCodeNm'] or o['lfstsAreaBrtcCodeNm'] or ''
        ty = '매입임대' if (o['suplyTyNm'] or '').startswith('다가구') else (o['suplyTyNm'] or '공공임대')
        t = clean_title(o['pblancNm'])
        items.append(dict(i=k, t=t, a=o['suplyInsttNm'], r=SIDO.get(sd, sd), k=ty, w=c['w'], y=int('청년' in t or ty == '행복주택')))
    return items, fresh, len(rows)


def soco(p):
    items = []
    for n in range(1, 4):
        p.goto(f'{SOCO}&pageIndex={n}', timeout=60000); p.wait_for_selector('table tr a[href*=boardId]', timeout=20000)
        rows = p.evaluate("[...document.querySelectorAll('table tr')].map(t=>[...t.children].map(c=>c.innerText.trim()).concat([(t.querySelector('a')||{getAttribute(){return ''}}).getAttribute('href')||'']))")
        good = [r for r in rows if len(r) == 7 and r[0].isdigit() and re.fullmatch(r'\d{4}-\d\d-\d\d', r[4])]
        if not good: raise RuntimeError('청년안심주택 목록 형식이 바뀌었습니다')
        for r in good:
            m = re.search(r'boardId=(\d+)', r[6])
            if not m or r[4] < TODAY: continue
            t = re.sub(r'^\[[^\]]*\]\s*', '', r[2]).replace(' 추가모집공고', ' 추가모집').replace(' 최초모집공고', ' 최초모집')
            kind = '청년안심주택(민간임대)' if '민간' in r[1] else '청년안심주택(공공임대)'
            items.append(dict(i='s' + m[1], t=clean_title(t), a='서울시 청년안심주택', r='서울', k=kind, w=[[r[4], r[4]]], y=1))
    return list({x['i']: x for x in items}.values())


def git(*a):
    return subprocess.run(['git', '-C', ROOT, *a], check=True, capture_output=True, text=True, encoding='utf-8', errors='replace', creationflags=subprocess.CREATE_NO_WINDOW).stdout


def main():
    from playwright.sync_api import sync_playwright
    prev = read(OUT, {'at': '', 'items': []})
    with sync_playwright() as pw:
        b = pw.chromium.launch(channel='chrome', headless=True)
        try:
            p = b.new_page(locale='ko-KR')
            mine, cache, total = myhome(p, read(CACHE, {}))
            try: seoul = soco(p)
            except Exception as e:
                log(f'청년안심주택 수집 실패, 이전 목록 유지: {e}')
                seoul = [x for x in prev['items'] if x['i'].startswith('s') and x['w'][-1][1] >= TODAY]
        finally: b.close()
    old = sum(not x['i'].startswith('s') and x['w'][-1][1] >= TODAY for x in prev['items'])
    if not mine or len(mine) < old * 0.5: raise RuntimeError(f'마이홈 건수가 너무 줄었습니다 {old} → {len(mine)}')
    items = sorted(mine + seoul, key=lambda x: (x['w'][0], x['i']))
    tmp = OUT + '.tmp'
    with open(tmp, 'w', encoding='utf-8', newline='\n') as f: json.dump({'at': TODAY, 'items': items}, f, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, OUT)
    with open(CACHE, 'w', encoding='utf-8') as f: json.dump(cache, f)
    log(f'수집 완료: 마이홈 {len(mine)}건(모집중 {total}건 중), 청년안심주택 {len(seoul)}건')
    if '--no-push' not in sys.argv:
        git('add', 'rent.json')
        if git('status', '--porcelain', 'rent.json').strip():
            git('commit', '-m', f'공고 목록 갱신 {TODAY}', '--', 'rent.json')
        git('-c', 'credential.helper=', '-c', 'credential.helper=!gh auth git-credential', 'push', 'origin', 'main')
        log('올리기 완료')
    with open(OKFILE, 'w') as f: f.write(TODAY)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace') if sys.stdout else None
    try: main()
    except Exception as e:
        extra = (getattr(e, 'stderr', '') or '')[:300]
        log('실패: ' + ''.join(traceback.format_exception_only(type(e), e)).strip()[:400] + ' ' + extra)
        try: last = open(OKFILE).read().strip()
        except OSError: last = ''
        if last and (dt.date.fromisoformat(TODAY) - dt.date.fromisoformat(last)).days >= 3:
            subprocess.run(['msg', os.environ.get('USERNAME', '*'), f'청약캘린더 임대 공고 자동 갱신이 {last} 이후 멈췄습니다. Claude에게 확인을 요청해 주세요.'], check=False)
        sys.exit(1)
