#!/usr/bin/env python3
"""Claude Code Wrapped: turn your local Claude Code data into a year-in-review story.

  python3 wrapped.py scan  [--claude-dir DIR] [--year 2026] [--label Mac] [--out raw.json]
  python3 wrapped.py build raw.json [raw2.json ...] [--story story.json] [--name NAME] [--out wrapped.html] [--data-out data.json]

`scan` reads ~/.claude (stats-cache.json, history.jsonl, projects/**/*.jsonl) and writes one
mergeable raw file. Run it on every computer you use Claude Code on, then pass all the raw
files to `build`. Nothing leaves your machine.
"""
import argparse, gzip, json, os, platform, re, sys, socket
from collections import Counter, defaultdict
from datetime import datetime, date, timedelta, timezone
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, '..', 'template', 'wrapped.html')
LOCAL_TZ = datetime.now().astimezone().tzinfo

SKIP = ('{"type":"api-request', '{"type":"file-history', '{"type":"data-flow', '{"type":"queue-operation',
        '{"type":"last-prompt', '{"type":"mode"', '{"type":"permission-mode', '{"type":"atis', '{"type":"bridge',
        '{"type":"history-suppression', '{"type":"session-owner', '{"type":"derived-from', '{"type":"tools-used')


def local_day(ts):
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace('Z', '+00:00')).astimezone(LOCAL_TZ).strftime('%Y-%m-%d')
    except Exception:
        return None


def tool_detail(name, inp):
    if not isinstance(inp, dict):
        return ''
    if name in ('Bash', 'PowerShell'):
        return (inp.get('command') or '').strip()[:200]
    if name in ('Edit', 'Write', 'MultiEdit', 'NotebookEdit'):
        return inp.get('file_path') or inp.get('notebook_path') or ''
    if name == 'Skill':
        return inp.get('skill') or inp.get('command') or ''
    if name == 'WebFetch':
        return inp.get('url') or ''
    return ''


# ---------------------------------------------------------------- scan (per file, in worker processes)
def scan_file(args):
    path, year, cutoff = args
    ys = str(year)
    out = dict(asst=[], tools=[], uu=[], errs=[], inter=[], costs={}, titles={}, sess={})
    side_file = os.sep + 'subagents' + os.sep in path
    try:
        f = open(path, 'r', encoding='utf-8', errors='replace')
    except OSError:
        return out
    with f:
        for line in f:
            if line.startswith(SKIP):
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            t = d.get('type')
            sid = d.get('sessionId')
            if t in ('user', 'assistant'):
                ts = d.get('timestamp')
                day = local_day(ts)
                if not day or not day.startswith(ys):
                    continue
                if day > cutoff and d.get('uuid'):
                    out['uu'].append((d['uuid'], day))
                side = bool(d.get('isSidechain')) or side_file
                if sid:
                    s = out['sess'].setdefault(sid, [ts, ts, d.get('entrypoint') or '', 0, d.get('version') or ''])
                    if ts < s[0]: s[0] = ts
                    if ts > s[1]: s[1] = ts
                if t == 'assistant':
                    m = d.get('message') or {}
                    model = m.get('model') or ''
                    if model == '<synthetic>':
                        continue
                    u = m.get('usage') or {}
                    out['asst'].append((m.get('id') or d.get('uuid'), day, model, u.get('input_tokens') or 0,
                                        u.get('output_tokens') or 0, u.get('cache_read_input_tokens') or 0,
                                        u.get('cache_creation_input_tokens') or 0, sid if not side else None))
                    for c in m.get('content') or []:
                        if isinstance(c, dict) and c.get('type') == 'tool_use':
                            out['tools'].append((c.get('id'), c.get('name') or '', tool_detail(c.get('name'), c.get('input'))))
                else:
                    cont = (d.get('message') or {}).get('content')
                    items = cont if isinstance(cont, list) else [{'type': 'text', 'text': cont}] if isinstance(cont, str) else []
                    for c in items:
                        if not isinstance(c, dict):
                            continue
                        if c.get('type') == 'tool_result' and c.get('is_error'):
                            out['errs'].append(c.get('tool_use_id'))
                        if c.get('type') == 'text' and '[Request interrupted by user' in (c.get('text') or ''):
                            out['inter'].append(d.get('uuid'))
            elif t == 'cost-state' and sid:
                out['costs'][sid] = [d.get('totalCostUSD') or 0, d.get('totalLinesAdded') or 0,
                                     d.get('totalLinesRemoved') or 0, d.get('totalAPIDuration') or 0, d.get('startTime') or 0]
            elif t in ('ai-title', 'summary'):
                k = sid or d.get('leafUuid')
                if k and (d.get('aiTitle') or d.get('summary')):
                    out['titles'][k] = d.get('aiTitle') or d.get('summary')
    return out


def find_claude_dir(given):
    if given:
        return os.path.expanduser(given)
    env = os.environ.get('CLAUDE_CONFIG_DIR')
    if env:
        return os.path.expanduser(env)
    return os.path.expanduser('~/.claude')


def default_label():
    s = platform.system()
    return {'Darwin': 'Mac', 'Windows': 'Windows', 'Linux': 'Linux'}.get(s, s or 'Computer')


def scan(a):
    cdir = find_claude_dir(a.claude_dir)
    year = a.year
    ys = str(year)
    if not os.path.isdir(cdir):
        sys.exit(f'No Claude Code folder at {cdir}. Pass --claude-dir.')
    raw = dict(v=1, year=year, label=a.label or default_label(), scanned=datetime.now().isoformat(timespec='seconds'))

    # ---- stats-cache.json: long-range daily aggregates that survive transcript cleanup
    st = {}
    try:
        st = json.load(open(os.path.join(cdir, 'stats-cache.json'), encoding='utf-8'))
    except Exception:
        pass
    da = st.get('dailyActivity') or []
    raw['stats_last'] = st.get('lastComputedDate') or (max((x.get('date') for x in da), default=None))
    raw['days_stats'] = {x['date']: x.get('messageCount', 0) for x in da if str(x.get('date', '')).startswith(ys)}
    raw['stats_sessions'] = sum(x.get('sessionCount', 0) for x in da if str(x.get('date', '')).startswith(ys))
    raw['stats_tools'] = sum(x.get('toolCallCount', 0) for x in da if str(x.get('date', '')).startswith(ys))
    dmt = {x['date']: x.get('tokensByModel') or {} for x in (st.get('dailyModelTokens') or []) if x.get('date')}
    mu = st.get('modelUsage') or {}
    tot_m = {m: (v.get('inputTokens', 0) + v.get('outputTokens', 0) + v.get('cacheReadInputTokens', 0) + v.get('cacheCreationInputTokens', 0)) for m, v in mu.items()}
    out_all = sum(v.get('outputTokens', 0) for v in mu.values())
    daily_all = Counter()
    daily_year = Counter()
    first_seen = {}
    for dd, tm in sorted(dmt.items()):
        for m, n in tm.items():
            daily_all[m] += n
            if dd.startswith(ys):
                daily_year[m] += n
                first_seen.setdefault(m, dd)
    # tokens for days stats knows about but has no per-model detail: split by messages
    covered = set(dmt)
    unc_all = sum(x.get('messageCount', 0) for x in da if x.get('date') not in covered)
    unc_year = sum(x.get('messageCount', 0) for x in da if x.get('date') not in covered and str(x.get('date')).startswith(ys))
    share = (unc_year / unc_all) if unc_all else (1.0 if str(st.get('firstSessionDate', ''))[:4] == ys else 0.0)
    models = Counter()
    for m in set(tot_m) | set(daily_all):
        extra = max(0, tot_m.get(m, 0) - daily_all.get(m, 0))
        v = daily_year.get(m, 0) + extra * share
        if v > 0:
            models[m] = int(v)
    stats_tok = sum(models.values())
    all_tok = sum(tot_m.values()) or sum(daily_all.values())
    raw['stats_output'] = int(out_all * (stats_tok / all_tok)) if all_tok else 0
    raw['model_first'] = first_seen

    # ---- transcripts
    proj = os.path.join(cdir, 'projects')
    files = []
    for dp, dn, fn in os.walk(proj):
        for n in fn:
            if n.endswith('.jsonl'):
                p = os.path.join(dp, n)
                try:
                    if datetime.fromtimestamp(os.path.getmtime(p)).year >= year:
                        files.append(p)
                except OSError:
                    pass
    files.sort(key=lambda p: -os.path.getsize(p))
    cutoff = raw['stats_last'] if (raw['stats_last'] and raw['days_stats']) else '0000'
    print(f'[scan] {cdir}: {len(files)} transcript files, stats-cache through {raw["stats_last"]}', file=sys.stderr)
    asst, tools, uu, errs, inter, costs, titles, sess = {}, {}, {}, set(), set(), {}, {}, {}
    with Pool(max(1, min(os.cpu_count() or 2, 12))) as pool:
        for i, r in enumerate(pool.imap_unordered(scan_file, [(p, year, cutoff) for p in files], chunksize=4)):
            for x in r['asst']:
                asst.setdefault(x[0], x)
            for x in r['tools']:
                tools.setdefault(x[0], x)
            for u, dday in r['uu']:
                uu[u] = dday
            errs.update(r['errs'])
            inter.update(r['inter'])
            for k, v in r['costs'].items():
                if k not in costs or v[0] >= costs[k][0]:
                    costs[k] = v
            titles.update(r['titles'])
            for k, v in r['sess'].items():
                s = sess.setdefault(k, list(v))
                s[0] = min(s[0], v[0]); s[1] = max(s[1], v[1])
                if not s[4]: s[4] = v[4]
            if i and i % 2000 == 0:
                print(f'[scan] {i}/{len(files)}', file=sys.stderr)

    days_tx = Counter(uu.values())
    raw['days_tx'] = dict(days_tx)
    tx_models, tx_out, tx_first = Counter(), 0, {}
    replies = Counter()
    for (mid, day, model, i_, o_, cr, cc, sid) in asst.values():
        if sid:
            replies[sid] += 1
        if model and (model not in tx_first or day < tx_first[model]):
            tx_first[model] = day
        if day > cutoff:
            tx_models[model] += i_ + o_ + cr + cc
            tx_out += o_
    for m, d0 in tx_first.items():
        if m not in raw['model_first'] or d0 < raw['model_first'][m]:
            raw['model_first'][m] = d0
    models.update(tx_models)
    raw['models'] = {m: int(v) for m, v in models.items() if v > 0 and m}
    raw['output_tokens'] = int(raw['stats_output'] + tx_out)

    tc = Counter(); bash = Counter(); git = Counter(); ext = Counter(); mcp = Counter(); skills = Counter(); dom = Counter()
    for (tid, name, det) in tools.values():
        tc[name] += 1
        if name.startswith('mcp__'):
            parts = name.split('__')
            srv = parts[1] if len(parts) > 1 else name
            srv = re.sub(r'^(plugin_[^_]+_|claude_ai_)', '', srv)
            mcp[srv] += 1
        elif name in ('Bash', 'PowerShell') and det:
            cmd = det
            m = re.match(r'^\s*cd\s+("[^"]*"|\S+)\s*(&&|;)\s*(.*)$', cmd, re.S)
            if m:
                cmd = m.group(3)
            w = cmd.split()
            if w:
                k = w[0]
                if re.match(r'^[A-Z_]+=', k) and len(w) > 1:
                    k = w[1]
                bash[os.path.basename(k.strip('"\'()'))[:24]] += 1
            for g in re.finditer(r'\bgit\s+(?:-C\s+\S+\s+)?([a-z-]+)', det):
                git[g.group(1)] += 1
        elif name in ('Edit', 'Write', 'MultiEdit', 'NotebookEdit') and det:
            e = os.path.splitext(det.replace('\\', '/'))[1].lower()
            if e:
                ext[e] += 1
        elif name == 'Skill' and det:
            skills[det] += 1
        elif name == 'WebFetch' and det:
            dom[re.sub(r'^https?://(www\.)?', '', det).split('/')[0].lower()] += 1
    raw['tools'] = dict(tc); raw['bash'] = dict(bash.most_common(60)); raw['git'] = dict(git); raw['ext'] = dict(ext.most_common(40))
    raw['mcp'] = dict(mcp); raw['skills'] = dict(skills.most_common(40)); raw['domains'] = dict(dom.most_common(40))
    raw['tool_errors'] = len(errs); raw['interrupts'] = len(inter)

    ys_sess = {k: v for k, v in sess.items() if v[0] and (local_day(v[0]) or '').startswith(ys)}
    raw['tx_sessions'] = len(ys_sess)
    raw['headless'] = sum(1 for v in ys_sess.values() if str(v[2]).startswith('sdk'))
    vers = sorted({v[4] for v in ys_sess.values() if v[4]}, key=lambda s: [int(x) if x.isdigit() else 0 for x in re.split(r'[.\-]', s)])
    raw['versions'] = [len(vers), vers[0] if vers else None, vers[-1] if vers else None]
    c_year = {k: v for k, v in costs.items() if k in ys_sess}
    raw['cost_usd'] = round(sum(v[0] for v in c_year.values()), 2)
    raw['lines_added'] = sum(v[1] for v in c_year.values())
    raw['lines_removed'] = sum(v[2] for v in c_year.values())
    raw['api_hours'] = round(sum(v[3] for v in c_year.values()) / 3.6e6, 1)
    top = []
    for sid, n in replies.most_common(60):
        if sid not in ys_sess:
            continue
        t = titles.get(sid)
        if not t:
            continue
        s = ys_sess[sid]
        top.append(dict(title=re.sub(r'\s*⑂.*$', '', t).strip()[:80], replies=n, start=s[0], end=s[1], headless=str(s[2]).startswith('sdk')))
    # forks repeat their parent's title: keep the biggest
    seen = set(); raw['sessions_top'] = []
    for s in top:
        if s['title'].lower() in seen:
            continue
        seen.add(s['title'].lower()); raw['sessions_top'].append(s)
        if len(raw['sessions_top']) >= 12:
            break

    # ---- history.jsonl: what you typed
    prompts = []
    hp = os.path.join(cdir, 'history.jsonl')
    if os.path.exists(hp):
        for l in open(hp, encoding='utf-8', errors='replace'):
            try:
                d = json.loads(l)
                t = datetime.fromtimestamp(d['timestamp'] / 1000, LOCAL_TZ)
            except Exception:
                continue
            if t.year != year:
                continue
            prompts.append([t.isoformat(timespec='seconds'), (d.get('display') or '')[:20000], d.get('project') or ''])
    prompts.sort()
    raw['prompts'] = prompts
    out = a.out or f'raw-{raw["label"].lower()}-{year}.json'
    with open(out, 'w', encoding='utf-8') as f:
        json.dump(raw, f)
    print(f'[scan] wrote {out}: {len(prompts)} prompts, {len(asst)} Claude replies, {len(tools)} tool calls', file=sys.stderr)


# ---------------------------------------------------------------- build
MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
VOCAB = ['please', 'thanks', 'thank', 'sorry', 'yes', 'no', 'why', 'bruh', 'bro', 'dude', 'lol', 'lmao', 'wtf', 'fuck', 'fucking',
         'shit', 'damn', 'ok', 'okay', 'continue', 'again', 'still', 'perfect', 'great', 'amazing', 'nice', 'wow', 'hmm', 'ugh',
         'yeah', 'yep', 'nope', 'cool', 'awesome', 'love', 'hate', 'broken', 'go', 'stop', 'wait', 'actually', 'literally']
SWEARS = {'fuck', 'fucking', 'shit', 'wtf', 'damn', 'crap', 'bullshit', 'fucked', 'ffs'}
STOP = set("""the a an to and of i is it in for this that you on with be can we my me so do are what all at as but if or not have just like make it's
i'm from want how out use should there them its about also see some get by your which now one more then up these any those has was will would our us
they need let don't dont im its were been being into than other only even very really here where when who whom does did doing done also too can't cant
same each such own over under again further once both few most no nor off yes yeah ok okay please thanks""".split())


def pretty_model(m):
    s = m.lower()
    s = re.sub(r'-\d{8}$', '', s)
    s = re.sub(r'\[.*\]$', '', s)
    mm = re.match(r'^claude-(opus|sonnet|haiku|fable|instant)-(\d+)(?:-(\d+))?$', s)
    if mm:
        v = mm.group(2) + ('.' + mm.group(3) if mm.group(3) else '')
        return f'{mm.group(1).title()} {v}', True
    mm = re.match(r'^claude-(\d+)(?:-(\d+))?-(opus|sonnet|haiku)$', s)
    if mm:
        v = mm.group(1) + ('.' + mm.group(2) if mm.group(2) else '')
        return f'{mm.group(3).title()} {v}', True
    if s.startswith('claude'):
        return m, True
    nice = re.sub(r'[-_]', ' ', m).strip()
    return nice[:1].upper() + nice[1:], False


def project_name(p):
    p = (p or '').replace('\\', '/').rstrip('/')
    p = re.sub(r'/\.claude/worktrees/[^/]+.*$', '', p)
    home = os.path.expanduser('~').replace('\\', '/').rstrip('/')
    if not p or p.lower() == home.lower() or re.match(r'^[a-zA-Z]:$', p) or re.match(r'^(/Users|/home|[a-zA-Z]:/Users)/[^/]+$', p, re.I):
        return '~'
    return p.split('/')[-1] or p


def streaks(days):
    if not days:
        return []
    ds = sorted(date.fromisoformat(d) for d in days)
    runs, s, p = [], ds[0], ds[0]
    for x in ds[1:]:
        if (x - p).days == 1:
            p = x
            continue
        runs.append((s, p)); s = p = x
    runs.append((s, p))
    return runs


def build(a):
    raws = [json.load(open(p, encoding='utf-8')) for p in a.raw]
    if not raws:
        sys.exit('Pass at least one raw file from `scan`.')
    year = raws[0]['year']
    story = {}
    if a.story and os.path.exists(a.story):
        story = json.load(open(a.story, encoding='utf-8'))
    today = date.today()
    end = min(today, date(year, 12, 31))
    elapsed = (end - date(year, 1, 1)).days + 1

    # ---------- per-day messages: stats-cache where it has the day, transcripts after it
    msgs = Counter(); prompts_day = Counter(); mach_days = []
    for r in raws:
        md = Counter()
        sl = r.get('stats_last') or '0000'
        for d, n in r.get('days_stats', {}).items():
            md[d] += n
        for d, n in r.get('days_tx', {}).items():
            if d > sl or not r.get('days_stats'):
                md[d] = max(md[d], n) if d in r.get('days_stats', {}) else md[d] + n
        pd = Counter(p[0][:10] for p in r['prompts'])
        msgs.update(md); prompts_day.update(pd)
        mach_days.append(set(d for d, n in md.items() if n > 0) | set(pd))
    active = set(d for d, n in msgs.items() if n > 0) | set(prompts_day)
    active = {d for d in active if d <= end.isoformat()}
    runs = streaks(active)
    cur = next(((s, e) for s, e in runs if e >= end - timedelta(days=1)), None)
    longest = max(runs, key=lambda r: (r[1] - r[0]).days) if runs else None
    show = cur if cur and (cur[1] - cur[0]).days + 1 >= 3 else longest
    streak = None
    if show:
        n = (show[1] - show[0]).days + 1
        quiet = [(show[0] + timedelta(days=i)).isoformat() for i in range(n) if prompts_day[(show[0] + timedelta(days=i)).isoformat()] == 0]
        per = []
        if len(raws) > 1 and show is cur:
            for r, md in zip(raws, mach_days):
                rr = streaks(md)
                c2 = next(((s, e) for s, e in rr if e >= end - timedelta(days=1)), None)
                per.append([r['label'], (c2[1] - c2[0]).days + 1 if c2 else 0])
        streak = dict(days=n, start=show[0].isoformat(), end=show[1].isoformat(), current=show is cur, quiet=quiet, per_machine=per,
                      longest=(longest[1] - longest[0]).days + 1 if longest else n)

    # ---------- prompts
    P = sorted(p for r in raws for p in r['prompts'])
    typed = [p for p in P if not p[1].startswith('/')]
    words = [w for p in typed for w in re.findall(r"[a-z']+", p[1].lower())]
    voc = Counter(w for w in words if w in VOCAB)
    hours = [0] * 24; months = [0] * 12
    for p in P:
        t = datetime.fromisoformat(p[0]); hours[t.hour] += 1; months[t.month - 1] += 1
    slash = Counter(p[1].split()[0] for p in P if p[1].startswith('/') and len(p[1].split()[0]) < 30)
    longest_p = max(typed, key=lambda p: len(p[1]), default=None)
    proj = defaultdict(lambda: dict(n=0, months=Counter(), names=Counter(), first=None, last=None, machines=Counter()))
    for r in raws:
        for p in r['prompts']:
            k = project_name(p[2]).lower()
            if k == '~':
                continue
            e = proj[k]; e['n'] += 1; e['months'][int(p[0][5:7])] += 1; e['names'][project_name(p[2])] += 1; e['machines'][r['label']] += 1
            e['first'] = min(e['first'] or p[0], p[0]); e['last'] = max(e['last'] or p[0], p[0])
    projects = sorted(proj.values(), key=lambda e: -e['n'])
    projects_out = [dict(name=e['names'].most_common(1)[0][0], prompts=e['n'], first=e['first'][:10], last=e['last'][:10],
                         machine=e['machines'].most_common(1)[0][0]) for e in projects[:8]]

    # ---------- eras: the project that owned each month
    month_top = []
    for mi in range(1, 13):
        if date(year, mi, 1) > end:
            break
        best = max(projects, key=lambda e: e['months'][mi], default=None)
        n = sum(e['months'][mi] for e in projects)
        if best and best['months'][mi] >= 3:
            month_top.append([mi, best['names'].most_common(1)[0][0], n])
    groups = []
    for mi, pn, n in month_top:
        if groups and groups[-1]['proj'] == pn:
            groups[-1]['to'] = mi; groups[-1]['n'] += n
        else:
            groups.append(dict(proj=pn, frm=mi, to=mi, n=n))
    while len(groups) > 5:
        i = min(range(len(groups)), key=lambda i: groups[i]['n'])
        j = i - 1 if i > 0 and (i == len(groups) - 1 or groups[i - 1]['n'] <= groups[i + 1]['n']) else i + 1
        a_, b_ = sorted([i, j])
        keep = groups[a_] if groups[a_]['n'] >= groups[b_]['n'] else groups[b_]
        merged = dict(proj=keep['proj'], frm=groups[a_]['frm'], to=groups[b_]['to'], n=groups[a_]['n'] + groups[b_]['n'])
        groups[a_:b_ + 1] = [merged]
    eras = []
    for i, g in enumerate(groups):
        span = MONTHS[g['frm'] - 1] if g['frm'] == g['to'] else f"{MONTHS[g['frm'] - 1]} to {MONTHS[g['to'] - 1]}"
        others = Counter()
        for e in projects:
            for mi in range(g['frm'], g['to'] + 1):
                others[e['names'].most_common(1)[0][0]] += e['months'][mi]
        top3 = [k for k, _ in others.most_common(3)]
        eras.append(dict(name=g['proj'], months=span, blurb=f"{g['n']:,} prompts, mostly in {', '.join(top3[:-1]) + ' and ' + top3[-1] if len(top3) > 1 else top3[0]}."))
    for i, e in enumerate(story.get('eras') or []):
        if i < len(eras):
            eras[i].update({k: v for k, v in e.items() if k in ('name', 'blurb') and v})

    # ---------- models
    mt = Counter(); mfirst = {}
    for r in raws:
        mt.update(r.get('models', {}))
        for m, d0 in r.get('model_first', {}).items():
            if d0.startswith(str(year)) and (m not in mfirst or d0 < mfirst[m]):
                mfirst[m] = d0
    mods = defaultdict(lambda: dict(tokens=0, first=None, claude=True))
    for m, v in mt.items():
        name, is_c = pretty_model(m)
        e = mods[name]; e['tokens'] += v; e['claude'] = is_c
        f0 = mfirst.get(m)
        if f0 and (not e['first'] or f0 < e['first']):
            e['first'] = f0
    models = sorted([dict(name=k, **v) for k, v in mods.items()], key=lambda e: -e['tokens'])
    tokens = sum(e['tokens'] for e in models)
    claude_models = [m for m in models if m['claude'] and m['tokens'] > 0]
    flings = [m['name'] for m in models if not m['claude']]

    # ---------- tools & friends
    def merged(key):
        c = Counter()
        for r in raws:
            c.update(r.get(key, {}))
        return c
    tools = merged('tools'); bash = merged('bash'); git = merged('git'); ext = merged('ext'); mcp = merged('mcp'); dom = merged('domains')
    LANG = {'.ts': 'TypeScript', '.tsx': 'TypeScript', '.js': 'JavaScript', '.jsx': 'JavaScript', '.mjs': 'JavaScript', '.cjs': 'JavaScript',
            '.py': 'Python', '.md': 'Markdown', '.mdx': 'Markdown', '.html': 'HTML', '.css': 'CSS', '.scss': 'CSS', '.json': 'JSON',
            '.go': 'Go', '.rs': 'Rust', '.java': 'Java', '.kt': 'Kotlin', '.swift': 'Swift', '.rb': 'Ruby', '.php': 'PHP', '.c': 'C',
            '.h': 'C', '.cpp': 'C++', '.cc': 'C++', '.hpp': 'C++', '.cs': 'C#', '.sh': 'Shell', '.bash': 'Shell', '.zsh': 'Shell',
            '.ps1': 'PowerShell', '.sql': 'SQL', '.yaml': 'YAML', '.yml': 'YAML', '.toml': 'TOML', '.vue': 'Vue', '.svelte': 'Svelte',
            '.dart': 'Dart', '.lua': 'Lua', '.ex': 'Elixir', '.exs': 'Elixir', '.scala': 'Scala', '.r': 'R', '.ipynb': 'Jupyter',
            '.txt': 'Plain text', '.csv': 'CSV', '.tf': 'Terraform', '.zig': 'Zig', '.astro': 'Astro'}
    langs = Counter(); lang_ext = defaultdict(Counter)
    for e, n in ext.items():
        l = LANG.get(e)
        if l:
            langs[l] += n; lang_ext[l][e] += n
    MCPN = {'claude-in-chrome': 'Claude in Chrome', 'slack': 'Slack', 'playwright': 'Playwright', 'github': 'GitHub', 'exa': 'Exa',
            'context7': 'Context7', 'linear': 'Linear', 'notion': 'Notion', 'supabase': 'Supabase', 'vercel': 'Vercel', 'figma': 'Figma',
            'sentry': 'Sentry', 'stripe': 'Stripe', 'gmail': 'Gmail', 'google-drive': 'Google Drive', 'computer-use': 'Computer use'}
    mcp2 = Counter()
    for k, v in mcp.items():
        base = k.split('_')[-1] if k.startswith('plugin') else k
        nm = MCPN.get(base.lower(), MCPN.get(k.lower())) or ' '.join(w.upper() if len(w) <= 2 else w.title() for w in re.split(r'[-_ ]+', base) if w)
        mcp2[nm] += v
    n_tools = sum(tools.values())
    sessions = sum(max(r.get('stats_sessions', 0), r.get('tx_sessions', 0)) for r in raws)
    headless = sum(r.get('headless', 0) for r in raws)
    subagents = tools.get('Agent', 0) + tools.get('Task', 0)
    web = tools.get('WebSearch', 0) + tools.get('WebFetch', 0) + sum(v for k, v in tools.items() if re.search(r'search|fetch|scrape|crawl', k, re.I) and k.startswith('mcp__'))
    plan = tools.get('ExitPlanMode', 0) + tools.get('EnterPlanMode', 0)
    tests = sum(v for k, v in bash.items() if k in ('pytest', 'jest', 'vitest', 'mocha', 'go', 'cargo', 'rspec', 'phpunit'))
    errors = sum(r.get('tool_errors', 0) for r in raws)
    edits = tools.get('Edit', 0) + tools.get('MultiEdit', 0); writes = tools.get('Write', 0)
    avg_words = len(words) / max(1, len(typed))

    # ---------- club
    S_ = max(1, sessions); T_ = max(1, n_tools)
    score = {
        'Conductors': 2.2 * headless / S_ + min(1.2, subagents / S_) + (0.4 if tools.get('ScheduleWakeup', 0) + tools.get('Monitor', 0) > 50 else 0),
        'Researchers': 3.2 * web / T_,
        'Architects': min(1.5, 4 * plan / S_),
        'Debuggers': 4 * errors / T_ + 4 * tests / T_,
        'Vibe Coders': (0.5 if avg_words < 18 else 0) + 0.8 * writes / max(1, edits + writes),
        'Pair Programmers': 0.45 + 1.5 * edits / T_,
    }
    club = max(score, key=score.get)
    CLUBS = {'Pair Programmers': 'One session, eyes on every diff', 'Architects': 'Plan mode first, code later',
             'Debuggers': 'Stack traces are a love language', 'Vibe Coders': '“make it pop”',
             'Researchers': 'Tabs open: all of them', 'Conductors': 'Bots, forks and monitors, all at once'}
    CLUB_LINE = {'Conductors': "You don't pair with Claude. You run an orchestra of them.",
                 'Researchers': "Before Claude writes a line, you send it to read half the internet.",
                 'Architects': 'Measure twice, prompt once.',
                 'Debuggers': 'You and Claude spent the year staring at stack traces together.',
                 'Vibe Coders': 'You describe the vibe. Claude handles the rest.',
                 'Pair Programmers': 'Side by side, one diff at a time.'}
    peak = max(range(24), key=lambda h: hours[h]) if any(hours) else 12
    role = 'night-shift lead' if peak < 5 else 'early bird' if peak < 9 else 'day-shift regular' if peak < 18 else 'evening closer'
    cstats = []
    def add(v, l):
        if v: cstats.append([v, l])
    if club == 'Conductors':
        add(headless, 'headless sessions run by your bots'); add(subagents, 'subagents spawned'); add(tools.get('ScheduleWakeup', 0), 'wake-ups scheduled'); add(tools.get('Monitor', 0), 'monitors watched')
    if club == 'Researchers':
        add(tools.get('WebSearch', 0), 'web searches'); add(tools.get('WebFetch', 0), 'pages read')
    add(sessions, 'sessions'); add(n_tools, 'tool calls'); add(subagents, 'subagents spawned'); add(git.get('commit', 0), 'git commits')
    seen_l = set(); cstats = [c for c in cstats if not (c[1] in seen_l or seen_l.add(c[1]))][:4]

    # ---------- biggest day
    big = max(msgs.items(), key=lambda kv: kv[1], default=(None, 0))
    bigday = None
    if big[0]:
        dp = [p for p in P if p[0][:10] == big[0]]
        sl = Counter(p[1].split()[0] for p in dp if p[1].startswith('/'))
        pick = []
        cand = [p for p in dp if not p[1].startswith('/') and len(p[1].strip()) >= 12
                and not re.search(r'[│┃|─━┌┐└┘├┤╭╮╰╯]', p[1][:200])
                and sum(ch.isalpha() for ch in p[1][:90]) >= 0.6 * len(p[1][:90].replace(' ', ''))]
        if cand:
            idx = sorted(set([0, len(cand) - 1] + [int(len(cand) * f) for f in (.25, .5, .75)]))
            for i in idx[:5]:
                pick.append([cand[i][0][11:16], cand[i][1].replace('\n', ' ')[:90]])
        if sl:
            k, n = sl.most_common(1)[0]
            if n > 1:
                last_t = max(p[0] for p in dp if p[1].split()[0] == k)
                pick.append([last_t[11:16], f'{k}  ({n} times today)'])
        pick.sort()
        bigday = dict(date=big[0], messages=big[1], prompts=len(dp), slash=sl.most_common(3), log=pick)

    # ---------- comparisons
    nwords = len(words)
    BOOKS = [('The Great Gatsby', 47094), ('the first Harry Potter book', 76944), ('The Hobbit', 95356), ('Moby-Dick', 206052),
             ('the first three Harry Potter books', 269338), ('the whole Lord of the Rings trilogy', 455125), ('War and Peace', 587287),
             ('the entire Harry Potter series', 1084170)]
    book = max((b for b in BOOKS if b[1] <= nwords), key=lambda b: b[1], default=None)
    interrupts = sum(r.get('interrupts', 0) for r in raws)
    twin = min(((w, n) for w, n in voc.items() if n > 20), key=lambda wn: abs(wn[1] - interrupts), default=None)
    if twin and interrupts and abs(twin[1] - interrupts) / max(interrupts, 1) > 0.06:
        twin = None

    first_day = min(active) if active else None
    machines = []
    for r, md in zip(raws, mach_days):
        machines.append(dict(label=r['label'], prompts=len(r['prompts']), first=min(md) if md else None,
                             tokens=sum(r.get('models', {}).values()), sessions=max(r.get('stats_sessions', 0), r.get('tx_sessions', 0)),
                             shell=r.get('tools', {}).get('PowerShell', 0)))
    machines.sort(key=lambda m: m['first'] or '9')
    versions = [0, None, None]
    for r in raws:
        v = r.get('versions') or [0, None, None]
        versions[0] = max(versions[0], v[0])
        versions[1] = min([x for x in (versions[1], v[1]) if x], default=None)
        versions[2] = max([x for x in (versions[2], v[2]) if x], default=None)

    D = dict(
        year=year, name=a.name or story.get('name'), today=end.isoformat(), elapsed=elapsed,
        machines=machines,
        totals=dict(messages=sum(msgs.values()), prompts=len(P), typed=len(typed), words=nwords, avg_words=round(avg_words, 1),
                    tokens=tokens, output_tokens=sum(r.get('output_tokens', 0) for r in raws), sessions=sessions, headless=headless,
                    subagents=subagents, tool_calls=n_tools, active_days=len(active), web_searches=tools.get('WebSearch', 0),
                    web_fetches=tools.get('WebFetch', 0), git_commits=git.get('commit', 0), tool_errors=errors, interrupts=interrupts,
                    wakeups=tools.get('ScheduleWakeup', 0), monitors=tools.get('Monitor', 0),
                    cost_usd=round(sum(r.get('cost_usd', 0) for r in raws)), lines_added=sum(r.get('lines_added', 0) for r in raws),
                    lines_removed=sum(r.get('lines_removed', 0) for r in raws), api_hours=round(sum(r.get('api_hours', 0) for r in raws)),
                    versions=versions),
        days={d: msgs[d] or prompts_day[d] for d in active},
        streak=streak, hours=hours, peak_hour=peak, quiet_hour=min(range(24), key=lambda h: hours[h]) if any(hours) else 9,
        night_prompts=sum(hours[0:5]), months=months, first_day=first_day,
        first_prompts=[[p[0], p[1][:160], project_name(p[2])] for p in typed[:2]],
        last_prompt=[typed[-1][0], typed[-1][1][:160]] if typed else None,
        longest_prompt=[len(longest_p[1]), longest_p[0], longest_p[1][:60]] if longest_p else None,
        biggest_day=bigday,
        models=[dict(name=m['name'], tokens=m['tokens'], first=m['first']) for m in claude_models],
        flings=flings,
        tools=[[k, v] for k, v in tools.most_common(12) if not k.startswith('mcp__')][:8],
        bash=bash.most_common(8),
        langs=[[l, n, lang_ext[l].most_common(1)[0][0]] for l, n in langs.most_common(6)],
        projects=projects_out, eras=eras,
        sessions=[s for s in (r_ for r in raws for r_ in r.get('sessions_top', []))],
        vocab=voc.most_common(16), please=voc.get('please', 0), thanks=voc.get('thanks', 0) + voc.get('thank', 0),
        sorry=voc.get('sorry', 0), swears=sum(n for w, n in voc.items() if w in SWEARS), twin=twin,
        top_words=[w for w, _ in Counter(w for w in words if w not in STOP and len(w) > 2).most_common(30)],
        slash=slash.most_common(8),
        mcp=mcp2.most_common(6), domains=dom.most_common(5),
        club=dict(name=club, tag=CLUBS[club], line=CLUB_LINE[club], role=role, stats=cstats, all=list(CLUBS.items())),
        book=book,
        story=story,
    )
    D['sessions'] = sorted(D['sessions'], key=lambda s: -s['replies'])[:5]
    if a.public:
        # shareable build: keep the counts, drop anything you typed or named
        D.update(first_prompts=[], last_prompt=None, projects=[], eras=[], sessions=[], top_words=[], domains=[], story={})
        D['longest_prompt'] = D['longest_prompt'][:2] if D['longest_prompt'] else None
        if D['biggest_day']:
            D['biggest_day']['log'] = []
    if story.get('club'):
        D['club'].update({k: v for k, v in story['club'].items() if k in ('role', 'line') and v})

    tpl = open(TEMPLATE, encoding='utf-8').read()
    payload = json.dumps(D, ensure_ascii=False).replace('</', '<\\/')
    html = tpl.replace('/*DATA*/null', payload)
    out = a.out or f'claude-code-wrapped-{year}.html'
    with open(out, 'w', encoding='utf-8') as f:
        f.write(html)
    if a.data_out:
        with open(a.data_out, 'w', encoding='utf-8') as f:
            json.dump(D, f, indent=1, ensure_ascii=False)
    t = D['totals']
    print(f"[build] wrote {out}\n  {t['messages']:,} messages, {t['prompts']:,} prompts, {tokens/1e9:.1f}B tokens, {t['active_days']} active days, "
          f"streak {streak['days'] if streak else 0}, club {club}, {len(eras)} eras, {len(D['sessions'])} titled sessions", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser(description='Claude Code Wrapped')
    sub = ap.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('scan', help='read ~/.claude and write a raw file')
    s.add_argument('--claude-dir'); s.add_argument('--year', type=int, default=date.today().year)
    s.add_argument('--label', help='name for this computer, e.g. "Work laptop"'); s.add_argument('--out')
    b = sub.add_parser('build', help='turn raw files into wrapped.html')
    b.add_argument('raw', nargs='+'); b.add_argument('--story'); b.add_argument('--name'); b.add_argument('--out'); b.add_argument('--data-out')
    b.add_argument('--public', action='store_true', help='leave out prompts, project names and session titles so you can share the file')
    a = ap.parse_args()
    scan(a) if a.cmd == 'scan' else build(a)


if __name__ == '__main__':
    main()
