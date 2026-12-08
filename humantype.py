#!/usr/bin/env python3
"""
HumanType v3 — VS Code extension ke saath real editor typing.
Usage: python3 humantype.py

Changes in v3:
  - Port auto-scan 7799-7829 (conflict fix)
  - Ping/pong server verification
  - Char-level resume (crash recovery)
  - Atomic progress file saves
  - GitHub rate limit → git clone fallback
  - Token NOT stored in progress file
  - Settings puchhe har restart pe
  - Editor protection via intended file path
"""

import os, sys, json, time, random, signal, socket, shutil, subprocess, tempfile
import urllib.request, urllib.error

# ─── CONFIG ──────────────────────────────────────────────────────────────────
PORT_START    = 7799
PORT_MAX      = 7829
HOST          = '127.0.0.1'
PROGRESS_FILE = '.humantype_progress.json'
PROGRESS_TMP  = '.humantype_progress.json.tmp'

SPEED_PRESETS = {'1': 180, '2': 100, '3': 60, '4': 30, '5': 15}
TYPO_PRESETS  = {'0': 0.0, '1': 0.04, '2': 0.08, '3': 0.14}

SKIP_DIRS = {
    'node_modules', '.git', 'dist', 'build', 'out', '.next',
    '__pycache__', '.cache', 'coverage', '.nyc_output', 'vendor',
    '.venv', 'venv', 'env', '.env', 'target', 'bin', 'obj',
}
SKIP_EXTS = {
    '.png', '.jpg', '.jpeg', '.gif', '.svg', '.ico',
    '.woff', '.woff2', '.ttf', '.eot', '.otf',
    '.mp4', '.mp3', '.wav', '.ogg',
    '.zip', '.tar', '.gz', '.rar', '.7z',
    '.lock', '.map', '.DS_Store', '.pyc', '.pyo',
    '.exe', '.dll', '.so', '.dylib',
    '.pdf', '.doc', '.docx', '.xls', '.xlsx',
}
MAX_FILE_SIZE = 150 * 1024  # 150 KB

# ─── COLORS ──────────────────────────────────────────────────────────────────
class C:
    RESET  = '\033[0m';  BOLD   = '\033[1m';  DIM    = '\033[2m'
    RED    = '\033[91m'; GREEN  = '\033[92m'; YELLOW = '\033[93m'
    BLUE   = '\033[94m'; PURPLE = '\033[95m'; CYAN   = '\033[96m'
    WHITE  = '\033[97m'

def p(text, *codes):
    print(''.join(codes) + text + C.RESET)

def banner():
    print(C.PURPLE + C.BOLD + r"""
  ██╗  ██╗██╗   ██╗███╗   ███╗ █████╗ ███╗   ██╗████████╗██╗   ██╗██████╗ ███████╗
  ██║  ██║██║   ██║████╗ ████║██╔══██╗████╗  ██║╚══██╔══╝╚██╗ ██╔╝██╔══██╗██╔════╝
  ███████║██║   ██║██╔████╔██║███████║██╔██╗ ██║   ██║    ╚████╔╝ ██████╔╝█████╗
  ██╔══██║██║   ██║██║╚██╔╝██║██╔══██║██║╚██╗██║   ██║     ╚██╔╝  ██╔═══╝ ██╔══╝
  ██║  ██║╚██████╔╝██║ ╚═╝ ██║██║  ██║██║ ╚████║   ██║      ██║   ██║     ███████╗
  ╚═╝  ╚═╝ ╚═════╝ ╚═╝     ╚═╝╚═╝  ╚═╝╚═╝  ╚═══╝   ╚═╝      ╚═╝   ╚═╝     ╚══════╝
""" + C.RESET)
    p('  VS Code editor mein real human-like typing  v3.0\n', C.DIM)

# ─── ATOMIC PROGRESS SAVE ────────────────────────────────────────────────────

def save_progress(data):
    """Atomic write: tmp file → rename. Token is never stored."""
    safe = {k: v for k, v in data.items() if k != 'token'}
    try:
        with open(PROGRESS_TMP, 'w') as f:
            json.dump(safe, f, indent=2)
        os.replace(PROGRESS_TMP, PROGRESS_FILE)
    except Exception as e:
        p(f'  ⚠  Progress save failed: {e}', C.YELLOW)

def load_progress():
    if os.path.exists(PROGRESS_FILE):
        try:
            with open(PROGRESS_FILE) as f:
                return json.load(f)
        except Exception:
            p('  ⚠  Progress file corrupt — ignoring', C.YELLOW)
    return None

def clear_progress():
    for f in (PROGRESS_FILE, PROGRESS_TMP):
        try: os.remove(f)
        except: pass

# ─── SOCKET CLIENT WITH AUTO PORT SCAN ───────────────────────────────────────

class VSCodeClient:
    def __init__(self):
        self.sock   = None
        self.buffer = ''
        self.port   = None

    def connect(self):
        """Try ports PORT_START..PORT_MAX until HumanType server found."""
        p(f'  🔌 HumanType extension dhundh raha hoon (ports {PORT_START}–{PORT_MAX})...', C.CYAN)
        for port in range(PORT_START, PORT_MAX + 1):
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(0.5)
                s.connect((HOST, port))
                s.settimeout(5.0)
                # Verify it's our extension via ping
                s.sendall((json.dumps({'action': 'ping'}) + '\n').encode())
                data = b''
                start = time.time()
                while time.time() - start < 3:
                    try:
                        chunk = s.recv(1024)
                        if chunk:
                            data += chunk
                            if b'\n' in data:
                                break
                    except socket.timeout:
                        break
                if b'"pong"' in data or b'pong' in data:
                    self.sock = s
                    self.port = port
                    p(f'  ✓ Connected — port {port}', C.GREEN, C.BOLD)
                    return
                else:
                    s.close()
            except (ConnectionRefusedError, OSError):
                pass
            except Exception:
                try: s.close()
                except: pass

        raise ConnectionError(
            f'HumanType extension nahi mili (ports {PORT_START}–{PORT_MAX}).\n'
            '  → VS Code mein Ctrl+Shift+P → "HumanType: Start Server" karo'
        )

    def send(self, obj):
        msg = json.dumps(obj) + '\n'
        self.sock.sendall(msg.encode())

    def recv(self, timeout=10):
        self.sock.settimeout(timeout)
        end = time.time() + timeout
        while time.time() < end:
            try:
                chunk = self.sock.recv(4096).decode()
                if chunk:
                    self.buffer += chunk
                    if '\n' in self.buffer:
                        line, self.buffer = self.buffer.split('\n', 1)
                        return json.loads(line)
            except socket.timeout:
                continue
            except Exception:
                break
        return None

    def type_file(self, filepath, content, config, start_char=0, on_progress=None):
        """
        Send type_content command.
        start_char: resume from this character offset (char-level resume).
        Returns (success: bool, chars_typed: int)
        """
        self.send({
            'action'    : 'type_content',
            'path'      : filepath,
            'content'   : content,
            'config'    : config,
            'start_char': start_char,
        })

        chars_typed = start_char
        while True:
            msg = self.recv(timeout=300)
            if not msg:
                p('  ✗ Extension ne respond nahi kiya (timeout)', C.RED)
                return False, chars_typed

            action = msg.get('action')
            if action == 'progress':
                chars_typed = msg.get('charsTyped', chars_typed)
                if on_progress:
                    on_progress(chars_typed, msg.get('total', len(content)), msg.get('wpm', 0))

            elif action == 'typing_done':
                return True, len(content)

            elif action == 'stopped':
                chars_typed = msg.get('charsTyped', chars_typed)
                return False, chars_typed

            elif action == 'error':
                p(f'  ✗ Extension error: {msg.get("message")}', C.RED)
                return False, chars_typed

    def stop(self):
        try: self.send({'action': 'stop'})
        except: pass

    def close(self):
        try: self.sock.close()
        except: pass


# ─── GITHUB FETCH (API + git clone fallback) ─────────────────────────────────

def parse_github_url(url):
    url = url.strip().rstrip('/')
    if 'github.com' in url:
        parts = url.split('github.com/')[-1].split('/')
    else:
        parts = url.split('/')
    parts = [x for x in parts if x and x not in ('tree', 'blob')]
    if len(parts) >= 2:
        return parts[0], parts[1]
    return None, None

def github_api(path, token=None):
    url = f'https://api.github.com{path}'
    req = urllib.request.Request(url)
    req.add_header('Accept', 'application/vnd.github.v3+json')
    req.add_header('User-Agent', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36')
    if token:
        req.add_header('Authorization', f'token {token}')
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode())

def fetch_raw_url(url, token=None):
    req = urllib.request.Request(url)
    req.add_header('User-Agent', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36')
    if token:
        req.add_header('Authorization', f'token {token}')
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read().decode('utf-8', errors='replace')

def _should_skip(path_):
    parts = path_.split('/')
    if any(d in SKIP_DIRS for d in parts[:-1]):
        return True
    _, ext = os.path.splitext(path_)
    if ext.lower() in SKIP_EXTS:
        return True
    return False

def get_files_via_api(owner, repo, token=None):
    """GitHub API tree walk. Raises on rate limit or error."""
    info   = github_api(f'/repos/{owner}/{repo}', token)
    branch = info.get('default_branch', 'main')
    tree   = github_api(f'/repos/{owner}/{repo}/git/trees/{branch}?recursive=1', token)
    files  = []
    for item in tree.get('tree', []):
        if item['type'] != 'blob': continue
        path_ = item['path']
        size  = item.get('size', 0)
        if _should_skip(path_): continue
        if size > MAX_FILE_SIZE: continue
        raw_url = f'https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{path_}'
        files.append({'path': path_, 'size': size, 'url': raw_url, 'source': 'api'})
    return files, branch

def get_files_via_clone(owner, repo):
    """
    Fallback when API rate-limited: git clone --depth 1, walk files.
    Returns list of dicts with 'path' and 'local' (absolute path on disk).
    clone_dir is returned separately so caller can clean up.
    """
    clone_dir = tempfile.mkdtemp(prefix='humantype_clone_')
    clone_url = f'https://github.com/{owner}/{repo}.git'
    p(f'  📥 git clone --depth 1 {clone_url}', C.CYAN)
    try:
        subprocess.run(
            ['git', 'clone', '--depth', '1', '--quiet', clone_url, clone_dir],
            check=True, timeout=120,
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
        )
    except subprocess.CalledProcessError as e:
        shutil.rmtree(clone_dir, ignore_errors=True)
        raise RuntimeError(f'git clone failed: {e.stderr.decode().strip()}')

    files = []
    for root, dirs, fnames in os.walk(clone_dir):
        # prune skip dirs in-place
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for fname in fnames:
            abs_path = os.path.join(root, fname)
            rel_path = os.path.relpath(abs_path, clone_dir)
            if _should_skip(rel_path): continue
            if os.path.getsize(abs_path) > MAX_FILE_SIZE: continue
            files.append({'path': rel_path, 'local': abs_path, 'source': 'clone'})

    return files, clone_dir

def get_all_files(owner, repo, token=None):
    p(f'\n  📡 Repo: {owner}/{repo}', C.CYAN)
    files  = []
    source = 'api'
    clone_dir = None

    # Try GitHub API first
    try:
        files, branch = get_files_via_api(owner, repo, token)
        p(f'  🌿 Branch: {branch}  |  API se {len(files)} files', C.GREEN)
    except urllib.error.HTTPError as e:
        if e.code in (403, 429):
            p(f'  ⚠  GitHub API rate limit ({e.code}) — git clone fallback...', C.YELLOW)
            files, clone_dir = get_files_via_clone(owner, repo)
            source = 'clone'
            p(f'  ✓ Clone se {len(files)} files', C.GREEN)
        else:
            raise

    files = smart_sort(files)
    p(f'  ✓ {len(files)} files type honge\n', C.GREEN)
    return files, clone_dir   # clone_dir is None when using API

def smart_sort(files):
    priority_names = {
        'package.json', 'readme.md', 'readme', '.env.example',
        'tsconfig.json', 'webpack.config.js', 'vite.config.js',
        'dockerfile', 'docker-compose.yml', '.gitignore',
    }
    def key(f):
        name  = os.path.basename(f['path']).lower()
        path_ = f['path'].lower()
        if name in priority_names:              return (0, path_)
        if 'test' in path_ or 'spec' in path_: return (3, path_)
        depth = path_.count('/')
        return (1 + min(depth, 1), path_)
    return sorted(files, key=key)

# ─── INPUT HELPERS ───────────────────────────────────────────────────────────

def ask(prompt, default=None, options=None):
    if default is not None:
        disp = f'  {prompt} [{C.CYAN}{default}{C.RESET}]: '
    else:
        disp = f'  {prompt}: '
    while True:
        try:
            val = input(disp).strip()
        except (EOFError, KeyboardInterrupt):
            print(); sys.exit(0)
        if not val and default is not None: return str(default)
        if not val:
            print(C.YELLOW + '    ↑ Zaroori hai.' + C.RESET); continue
        if options and val not in options:
            print(C.YELLOW + f'    ↑ Sirf {"/".join(options)} daalo.' + C.RESET); continue
        return val

def ask_config():
    """Ask typing settings — called on EVERY startup."""
    p('\n  ⚙  Typing Settings', C.CYAN, C.BOLD)
    p('  ' + '─'*42, C.DIM)

    p('\n  Speed:', C.WHITE)
    p('    1=Very Slow  2=Slow  3=Medium  4=Fast  5=Very Fast', C.DIM)
    speed = ask('Speed (1-5)', default='3', options=['1','2','3','4','5'])

    p('\n  Typo Rate:', C.WHITE)
    p('    0=None  1=Low(4%)  2=Medium(8%)  3=High(14%)', C.DIM)
    typo  = ask('Typo rate (0-3)', default='2', options=['0','1','2','3'])

    p('\n  AntiSlop toggles (y/n):', C.WHITE)
    nat   = ask('  Natural pauses after . , { etc', default='y', options=['y','n'])
    bk    = ask('  Backspace corrections',           default='y', options=['y','n'])
    think = ask('  Thinking pauses (random)',         default='y', options=['y','n'])
    varr  = ask('  Variable rhythm (burst/slow)',     default='y', options=['y','n'])

    return {
        'baseMs'         : SPEED_PRESETS[speed],
        'typoRate'       : TYPO_PRESETS[typo],
        'naturalPauses'  : nat.lower()   == 'y',
        'backspace'      : bk.lower()    == 'y',
        'thinkingPauses' : think.lower() == 'y',
        'variableRhythm' : varr.lower()  == 'y',
    }

# ─── SIGNAL HANDLER ──────────────────────────────────────────────────────────

_client  = None
_session = {}

def handle_interrupt(sig, frame):
    print(C.YELLOW + C.BOLD + '\n\n  ⏸  Ctrl+C — Ruk gaya!' + C.RESET)
    if _client:
        try: _client.stop()
        except: pass
    if _session:
        save_progress(_session)
        done  = sum(1 for f in _session.get('files', []) if f.get('done'))
        total = len(_session.get('files', []))
        p(f'  💾 Progress save hua → {PROGRESS_FILE}', C.GREEN)
        p(f'  📊 {done}/{total} files complete', C.DIM)
        p(f'  ▶  Resume: python3 humantype.py\n', C.CYAN)
    sys.exit(0)

signal.signal(signal.SIGINT, handle_interrupt)

# ─── MAIN ────────────────────────────────────────────────────────────────────

def main():
    global _client, _session
    banner()

    # ── Connect ──────────────────────────────────────────────────────────
    client = VSCodeClient()
    try:
        client.connect()
    except ConnectionError as e:
        p(f'\n  ✗ {e}', C.RED, C.BOLD)
        sys.exit(1)
    _client = client

    # ── Resume check ─────────────────────────────────────────────────────
    prev   = load_progress()
    resume = False

    if prev:
        done  = sum(1 for f in prev.get('files', []) if f.get('done'))
        total = len(prev.get('files', []))
        p('\n  🔄 Pichli session mili!', C.YELLOW, C.BOLD)
        p(f'     Repo    : {prev.get("repo_url", "?")}', C.DIM)
        p(f'     Progress: {done}/{total} files done', C.DIM)

        # Find current file and char offset
        cur_file = next((f for f in prev.get('files', []) if not f.get('done')), None)
        if cur_file:
            chars_done = cur_file.get('chars_done', 0)
            p(f'     Ruka tha: {cur_file["path"]} @ char {chars_done}', C.DIM)

        choice = ask('Resume karo? (y/n)', default='y', options=['y','n'])
        if choice == 'y':
            resume = True
        else:
            clear_progress()
            prev = None

    # ── Repo setup ───────────────────────────────────────────────────────
    clone_dir = None

    if resume and prev:
        repo_url  = prev['repo_url']
        # Token NOT stored — always ask fresh
        p('\n  🔑 GitHub Token (optional — private repo ke liye)', C.DIM)
        token = ask('Token (Enter skip karo)', default='') or None
        files = prev['files']
        p(f'\n  ✓ Resuming: {repo_url}', C.GREEN)
    else:
        p('\n  📦 GitHub Repo', C.CYAN, C.BOLD)
        p('  ' + '─'*42, C.DIM)
        repo_url = ask('GitHub repo URL')

        p('\n  🔑 GitHub Token (optional)', C.DIM)
        token = ask('Token (Enter skip karo)', default='') or None

        owner, repo = parse_github_url(repo_url)
        if not owner:
            p('\n  ✗ URL sahi nahi. Example: https://github.com/owner/repo', C.RED)
            sys.exit(1)

        try:
            raw, clone_dir = get_all_files(owner, repo, token)
        except Exception as e:
            p(f'\n  ✗ Repo fetch failed: {e}', C.RED)
            sys.exit(1)

        files = []
        for f in raw:
            files.append({
                'path'      : f['path'],
                'url'       : f.get('url'),       # None for clone-sourced
                'local'     : f.get('local'),     # None for api-sourced
                'source'    : f.get('source', 'api'),
                'done'      : False,
                'chars_done': 0,
            })

        p(f'\n  📋 Files preview ({len(files)} total):', C.CYAN)
        for i, f in enumerate(files[:12]):
            p(f'     {i+1:3}. {f["path"]}', C.DIM)
        if len(files) > 12:
            p(f'     ... aur {len(files)-12} files', C.DIM)

    # ── Settings — ALWAYS ask ────────────────────────────────────────────
    config = ask_config()

    # ── Save session (token excluded) ────────────────────────────────────
    _session = {
        'repo_url': repo_url,
        'config'  : config,
        'files'   : files,
        # token intentionally not stored
    }
    save_progress(_session)

    # ── Start typing ─────────────────────────────────────────────────────
    p('\n  🚀 Typing start! Ctrl+C = pause', C.GREEN, C.BOLD)
    p('  ' + '═'*60, C.DIM)

    total_files = len(files)
    done_files  = sum(1 for f in files if f.get('done'))

    for idx, finfo in enumerate(files):
        if finfo.get('done'):
            done_files += 1
            continue

        filepath   = finfo['path']
        source     = finfo.get('source', 'api')
        start_char = finfo.get('chars_done', 0)

        p(f'\n  ━━━ File {idx+1}/{total_files} ━━━', C.PURPLE, C.BOLD)
        p(f'  📄 {filepath}', C.WHITE, C.BOLD)
        if start_char > 0:
            p(f'  ↩  Resuming from char {start_char}', C.YELLOW)

        # ── Fetch content ─────────────────────────────────────────────
        try:
            print(C.DIM + '  ⬇  Content fetch ho raha hai...' + C.RESET, end='\r')
            if source == 'clone' and finfo.get('local'):
                with open(finfo['local'], 'r', errors='replace') as lf:
                    content = lf.read()
            elif finfo.get('url'):
                content = fetch_raw_url(finfo['url'], token)
            else:
                p(f'  ✗  No URL or local path — skip', C.RED)
                finfo['done'] = True
                save_progress(_session)
                continue
            p(f'  ✓  {len(content)} chars            ', C.GREEN)
        except Exception as e:
            p(f'  ✗  Fetch failed: {e} — skip', C.RED)
            finfo['done'] = True
            save_progress(_session)
            continue

        # ── Verify existing file content before typing ────────────────
        # (Extension will clear file before typing; just log the intent)
        if start_char > 0 and start_char >= len(content):
            p('  ✓  File already fully typed — skip', C.GREEN)
            finfo['done'] = True
            save_progress(_session)
            continue

        # ── Progress bar callback ─────────────────────────────────────
        def on_progress(chars, total, wpm, fi=finfo):
            pct     = chars / total * 100 if total else 0
            eta_s   = int((total - chars) * config['baseMs'] / 1000)
            eta_str = f'{eta_s//60}m {eta_s%60}s'
            bar_w   = 26
            filled  = int(bar_w * chars / total) if total else 0
            bar     = '█' * filled + '░' * (bar_w - filled)
            sys.stdout.write(
                C.CYAN +
                f'\r  [{bar}] {pct:5.1f}% | {wpm} WPM | ETA {eta_str}   ' +
                C.RESET
            )
            sys.stdout.flush()
            # Checkpoint: save every 100 chars
            fi['chars_done'] = chars
            if chars % 100 == 0:
                save_progress(_session)

        # ── Type via extension ────────────────────────────────────────
        ok, chars_typed = client.type_file(
            filepath, content, config,
            start_char=start_char,
            on_progress=on_progress
        )
        print()

        finfo['chars_done'] = chars_typed
        save_progress(_session)

        if not ok:
            p('\n  ⏸  Stopped. Progress saved.', C.YELLOW)
            if clone_dir:
                shutil.rmtree(clone_dir, ignore_errors=True)
            sys.exit(0)

        finfo['done'] = True
        done_files += 1
        save_progress(_session)
        p(f'  ✓  Done! ({done_files}/{total_files} files)', C.GREEN, C.BOLD)

        # Natural break between files
        if idx < total_files - 1:
            brk = random.uniform(1.5, 4.0)
            p(f'  ☕ Next file se pehle {brk:.1f}s break...', C.DIM)
            time.sleep(brk)

    # ── All done ─────────────────────────────────────────────────────────
    p('\n\n  ' + '═'*60, C.GREEN)
    p('  🎉 SARI FILES TYPE HO GAYI!', C.GREEN, C.BOLD)
    p(f'  📁 {total_files} files  |  {repo_url}', C.DIM)
    p('  ' + '═'*60 + '\n', C.GREEN)
    clear_progress()
    if clone_dir:
        shutil.rmtree(clone_dir, ignore_errors=True)
    client.close()

if __name__ == '__main__':
    main()
