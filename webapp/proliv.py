import sys, os, json, time

ROOTS = [x for x in os.environ.get('PROLIV_ROOTS', '').split(';') if x] or [
    r'Z:\Пр-во_мех\_ОТДЕЛ ИСПЫТАНИЙ МЕТРОЛОГИЧЕСКИХ',
    r'Z:\Пр-во_общ\_Задания в производство\Не выполненные',
]
CACHE = os.path.join(os.environ.get('TEMP', '.'), 'proliv_index.json')
DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'proliv_data')
TTL = 900  # seconds

CELLS = {
    'etalon': 'C2', 'date': 'I6', 'pip': 'B3', 'num': 'D3',
    'q_m3h': 'C6', 'q_lm': 'E6',
    'K1': 'G13', 'K2': 'G16', 'K3': 'G19', 'K4': 'G22', 'K5': 'G25', 'K6': 'G28',
    'F1': 'D13', 'F2': 'D16', 'F3': 'D19', 'F4': 'D22', 'F5': 'D25', 'F6': 'D28',
    'K7': 'G31', 'K8': 'G34', 'K9': 'G37', 'K10': 'G40',
    'F7': 'D31', 'F8': 'D34', 'F9': 'D37', 'F10': 'D40',
    'j3': 'J3',
}

def cell_ref(ref):
    letters = ''.join(c for c in ref if c.isalpha()).upper()
    row = int(''.join(c for c in ref if c.isdigit())) - 1
    col = 0
    for ch in letters:
        col = col * 26 + (ord(ch) - ord('A') + 1)
    return row, col - 1

def parse(path):
    import xlrd
    sh = xlrd.open_workbook(path).sheet_by_index(0)
    out = {}
    for key, ref in CELLS.items():
        r, c = cell_ref(ref)
        try:
            v = sh.cell_value(r, c)
            if isinstance(v, float) and v == int(v):
                v = int(v)
        except Exception:
            v = None
        out[key] = v
    return out

def load_index():
    # cached listing of *.xls* under ROOT; rebuilt when older than TTL
    try:
        with open(CACHE, encoding='utf-8') as f:
            data = json.load(f)
        if time.time() - data['ts'] < TTL:
            return data['files']
    except Exception:
        pass
    files = []
    for root in ROOTS:
        for dirpath, dirnames, filenames in os.walk(root):
            for fn in filenames:
                if fn.lower().endswith(('.xls', '.xlsx')) and not fn.startswith('~$'):
                    files.append(os.path.join(dirpath, fn))
    try:
        with open(CACHE, 'w', encoding='utf-8') as f:
            json.dump({'ts': time.time(), 'files': files}, f, ensure_ascii=False)
    except Exception:
        pass
    return files

def main():
    serial = sys.argv[1].strip()
    refresh = len(sys.argv) > 2 and sys.argv[2] == 'refresh'
    store = os.path.join(DATA_DIR, serial + '.json')
    # default mode: return stored data only, no network search at all
    if not refresh:
        try:
            with open(store, encoding='utf-8') as f:
                print(f.read())
                return
        except Exception:
            print(json.dumps({'found': False, 'serial': serial, 'path': '', 'nocache': True}, ensure_ascii=False))
            return
    result = {'found': False, 'serial': serial, 'path': ''}
    if serial:
        hits = [p for p in load_index() if serial in os.path.basename(p)]
        # "обратное" в имени = проливная обратного хода (для шифров с R/R2)
        rev_hits = [p for p in hits if 'обратное' in os.path.basename(p).lower()]
        hits = [p for p in hits if p not in rev_hits]
        if hits:
            hits.sort(key=lambda p: (0 if ' - ОК' in os.path.basename(p) else 1, p))
            path = hits[0]
            result.update({'found': True, 'path': path})
            try:
                result.update(parse(path))
            except Exception as e:
                result['error'] = str(e)
        if rev_hits:
            rev_hits.sort(key=lambda p: (0 if ' - ОК' in os.path.basename(p) else 1, p))
            rev = {'found': True, 'path': rev_hits[0]}
            try:
                rev.update(parse(rev_hits[0]))
            except Exception as e:
                rev['error'] = str(e)
            result['reverse'] = rev
        else:
            result['reverse'] = {'found': False, 'path': ''}
    # persist parsed data for instant future lookups
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(store, 'w', encoding='utf-8') as f:
            json.dump(result, f, ensure_ascii=False)
    except Exception:
        pass
    print(json.dumps(result, ensure_ascii=False))

if __name__ == '__main__':
    main()
