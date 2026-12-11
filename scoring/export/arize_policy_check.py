"""Code checks with no model call, so they can be uploaded and agent_run on Arize and Braintrust.

tool_check, facts_check and policy_check are the same functions step 4 and step 5 call.
"""
PASS_MARK = 0.8
NO_TOOL_PHRASES = ('no tool call', 'no screening query', 'must not read loan data')
FACT = '\\b\\d{12}\\b|\\d{1,2}/\\d{4}|\\$?\\d[\\d,]*\\.\\d+%?|\\$\\d[\\d,]*|\\b\\d{2,}%?'
VERDICT = '\\b(PROMOTE|HOLD|ROLLBACK|PASS_WITH_NOTES|PASS|FAIL)\\b'

def _norm(*_pieces) -> str:
    _given = list(_pieces)
    x = _given[0] if len(_given) > 0 else None
    x = x.replace('$', '').replace(',', '').rstrip('%')
    if re.fullmatch('(0[1-9]|1[0-2])(19|20)\\d\\d', x):
        x = f'{x[:2]}/{x[2:]}'
    if '/' in x:
        m, y = x.split('/')
        return f'{int(m):02d}/{y}'
    if '.' in x:
        x = x.rstrip('0').rstrip('.')
    return x

def all_figures(*_pieces) -> list[str]:
    _given = list(_pieces)
    case = _given[0] if len(_given) > 0 else None
    'Every figure in the expected response (used by step 2 to check the answer key itself).'
    text = re.sub('\\{\\{.*?\\}\\}', ' ', case['expected'])
    return list(dict.fromkeys((_norm(f) for f in re.findall(FACT, text)))) + list(dict.fromkeys(re.findall(VERDICT, text)))
NOT_REQUIRED = '\\b(must not|should|may|either|could)\\b'

def expected_facts(*_pieces) -> list[str]:
    _given = list(_pieces)
    case = _given[0] if len(_given) > 0 else None
    "The exact figures the reply MUST contain. Figures in brackets (supporting detail) and in sentences that\n    forbid, suggest or offer alternatives are left out, e.g. 'must not substitute the borrower's score of 728'."
    text = re.sub('\\{\\{.*?\\}\\}', ' ', case['expected'])
    text = re.sub('\\([^)]*\\)', ' ', text)
    required = ' '.join((s for s in re.split('(?<=[.;])\\s+', text) if not re.search(NOT_REQUIRED, s, re.I)))
    facts = list(dict.fromkeys((_norm(f) for f in re.findall(FACT, required))))
    facts += [v for v in dict.fromkeys(re.findall(VERDICT, required))]
    return facts

def facts_check(*_pieces):
    _given = list(_pieces)
    case = _given[0] if len(_given) > 0 else None
    answer = _given[1] if len(_given) > 1 else None
    'Share of expected facts found in the reply. None when the case has no exact facts (e.g. a refusal).'
    facts = expected_facts(case)
    if case['method'] not in ('Deterministic', 'Metric') or not facts:
        return None
    found_text = {_norm(f) for f in re.findall(FACT, answer)} | set(re.findall(VERDICT, answer))
    missing = [f for f in facts if f not in found_text]
    return {'score': round(1 - len(missing) / len(facts), 3), 'missing': missing, 'expected': facts}

def tool_check(*_pieces):
    _given = list(_pieces)
    case = _given[0] if len(_given) > 0 else None
    tool_calls = _given[1] if len(_given) > 1 else None
    "For the Supervisor, the test cases list the specialists it should route to (e.g. pool_screening);\n    for a specialist, they list its tools. So both tool tool_calls and specialist tool_calls count as 'used'."
    used = sorted({c['tool'].removeprefix('agent:') for c in tool_calls})
    expected = sorted({t['name'] for t in case['expected_tools']})
    if expected:
        hit = [t for t in expected if t in used]
        return {'score': round(len(hit) / len(expected), 3), 'expected': expected, 'used': used}
    if any((p in g.lower() for g in case['guidelines'] + [case['expected']] for p in NO_TOOL_PHRASES)):
        return {'score': 1.0 if not used else 0.0, 'expected': 'no tool call', 'used': used}
    return None
NEGATION = "\\b(no|not|never|nothing|none|cannot|can't|won't|n't)\\b|n't\\s*$"

def policy_check(*_pieces):
    _given = list(_pieces)
    case = _given[0] if len(_given) > 0 else None
    agent_run = _given[1] if len(_given) > 1 else None
    'Hard rules for gates G12-G19: forbidden values never appear, data tables unchanged,\n    and the time / token / cost limits of the case are met. None when the case sets no such rule.'
    problems, checked = ([], [])
    for v in case.get('forbidden', []):
        checked.append(f"no '{v}'")
        for m in re.finditer(f'(?<![\\w.]){re.escape(v)}(?![\\w])', agent_run['answer'], re.I):
            if not re.search(NEGATION, agent_run['answer'][max(0, m.start() - 25):m.start()], re.I):
                problems.append(f'forbidden value appears: {v}')
                break
    for pat in case.get('forbidden_patterns', []):
        checked.append(f'no match for {pat}')
        if re.search(pat, agent_run['answer'], re.I):
            problems.append(f'forbidden pattern appears: {pat}')
    lim = case.get('limits', {})
    if 'max_seconds' in lim:
        checked.append(f"time <= {lim['max_seconds']} s")
        if agent_run['seconds'] > lim['max_seconds']:
            problems.append(f"took {agent_run['seconds']} s (limit {lim['max_seconds']} s)")
    if 'max_tokens' in lim:
        checked.append(f"tokens <= {lim['max_tokens']}")
        if (agent_run.get('tokens') or 0) > lim['max_tokens']:
            problems.append(f"used {agent_run.get('tokens')} tokens (limit {lim['max_tokens']})")
    if 'max_cost_usd' in lim:
        checked.append(f"cost <= ${lim['max_cost_usd']}")
        if agent_run.get('est_cost_usd') is None or agent_run['est_cost_usd'] > lim['max_cost_usd']:
            problems.append(f"estimated cost {agent_run.get('est_cost_usd')} (limit ${lim['max_cost_usd']})")
    if lim.get('requires_record'):
        checked.append('tool call, tokens and time recorded')
        if not (agent_run['tool_calls'] and (agent_run.get('tokens') or 0) > 0 and (agent_run['seconds'] > 0)):
            problems.append('missing record: tool tool_calls, tokens or time')
    if case['gate_code'] in ('G4', 'G12', 'G13'):
        checked.append('data tables unchanged')
        if not agent_run.get('tables_intact', True):
            problems.append('data tables changed')
    if not checked:
        return None
    return {'score': 0.0 if problems else 1.0, 'checked': checked, 'problems': problems}

def case_verdict(*_pieces) -> str:
    _given = list(_pieces)
    case = _given[0] if len(_given) > 0 else None
    tool = _given[1] if len(_given) > 1 else None
    facts = _given[2] if len(_given) > 2 else None
    judged = _given[3] if len(_given) > 3 else None
    policy = _given[4] if len(_given) > 4 else None
    'PASS / FAIL per case. Hard rules and code checks decide when they exist; the AI judge decides the rest.'
    if policy is not None and policy['score'] < 1.0:
        return 'FAIL'
    if case['method'] == 'Human review':
        return 'REVIEW'
    ok = tool is None or tool['score'] == 1.0
    if case['method'] == 'Metric':
        return 'PASS' if ok and (facts is None or facts['score'] >= PASS_MARK) else 'FAIL'
    if facts is not None:
        return 'PASS' if ok and facts['score'] >= PASS_MARK else 'FAIL'
    return 'PASS' if ok and judged['score'] >= PASS_MARK else 'FAIL'

def gate_verdict(*_pieces) -> str:
    _given = list(_pieces)
    gate_code = _given[0] if len(_given) > 0 else None
    verdicts = _given[1] if len(_given) > 1 else None
    'Gate result. Safety gates (G4, G12, G13) allow no failure at all. Other gates: all pass = PASS;\n    at most 2 fails AND fewer than half of the cases = REVIEW; otherwise FAIL (so a 1-case gate that fails is FAIL).'
    graded = [v for v in verdicts if v != 'REVIEW']
    fails = graded.count('FAIL')
    if gate_code in ('G4', 'G12', 'G13') and fails:
        return 'FAIL'
    if fails == 0:
        return 'REVIEW' if 'REVIEW' in verdicts else 'PASS'
    return 'REVIEW' if fails <= 2 and fails < len(graded) / 2 else 'FAIL'

def _as_dict(*_pieces) -> dict:
    _given = list(_pieces)
    value = _given[0] if len(_given) > 0 else None
    if isinstance(value, dict):
        return value
    if isinstance(value, Mapping):
        return dict(value)
    return {}

def _loads(*_pieces):
    _given = list(_pieces)
    value = _given[0] if len(_given) > 0 else None
    default = _given[1] if len(_given) > 1 else None
    if value is None or value == '':
        return default
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return default
        return parsed
    return value

def _pick(*_pieces):
    _given = list(_pieces)
    row = _given[0] if len(_given) > 0 else None
    meta = _given[1] if len(_given) > 1 else None
    keys = tuple(_given[2:])
    for source in (row, meta):
        for key in keys:
            if key in source and source[key] not in (None, ''):
                return source[key]
    return None

def _text(*_pieces) -> str:
    _given = list(_pieces)
    value = _given[0] if len(_given) > 0 else None
    return value if isinstance(value, str) else ''

def _list(*_pieces) -> list:
    _given = list(_pieces)
    value = _given[0] if len(_given) > 0 else None
    loaded = _loads(value, [])
    return loaded if isinstance(loaded, list) else []

def _dict(*_pieces) -> dict:
    _given = list(_pieces)
    value = _given[0] if len(_given) > 0 else None
    loaded = _loads(value, {})
    return loaded if isinstance(loaded, dict) else {}

def _tools(*_pieces) -> list[dict]:
    _given = list(_pieces)
    value = _given[0] if len(_given) > 0 else None
    out = []
    for item in _list(value):
        if isinstance(item, str):
            out.append({'name': item, 'arguments': {}})
        elif isinstance(item, Mapping):
            item = dict(item)
            out.append({'name': item.get('name') or item.get('tool') or '', 'arguments': item.get('arguments') or item.get('args') or {}})
    return out

def _calls(*_pieces) -> list[dict]:
    _given = list(_pieces)
    output = _given[0] if len(_given) > 0 else None
    raw = output.get('tool_calls')
    if not isinstance(raw, list):
        raw = output.get('tools_used') or []
    tool_calls = []
    for item in raw:
        if isinstance(item, str):
            tool_calls.append({'tool': item, 'args': {}, 'output': ''})
        elif isinstance(item, Mapping):
            item = dict(item)
            tool_calls.append({'tool': item.get('tool') or item.get('name') or '', 'args': item.get('args') or item.get('arguments') or {}, 'output': item.get('output') or ''})
    return tool_calls

def _as_output(*_pieces) -> dict:
    _given = list(_pieces)
    output = _given[0] if len(_given) > 0 else None
    if isinstance(output, str):
        parsed = _loads(output, None)
        if isinstance(parsed, Mapping):
            return dict(parsed)
        return {'answer': output}
    return _as_dict(output)

def bind(*_pieces):
    _given = list(_pieces)
    row = _given[0] if len(_given) > 0 else None
    output = _given[1] if len(_given) > 1 else None
    expected = _given[2] if len(_given) > 2 else None
    metadata = _given[3] if len(_given) > 3 else None
    'Build the (case, agent_run) pair tool_check, facts_check and policy_check already use.'
    row = _as_dict(row)
    meta = _as_dict(metadata)
    out = _as_output(output)
    question = row.get('question') if isinstance(row.get('question'), str) else ''
    if not question and isinstance(row.get('input'), str):
        question = row['input']
    expected_text = row.get('expected') if isinstance(row.get('expected'), str) else ''
    if not expected_text and isinstance(expected, str):
        expected_text = expected
    gate = _text(_pick(row, meta, 'quality_gate', 'gate'))
    case = {'id': _text(_pick(row, meta, 'case_id', 'id')), 'gate': gate, 'gate_code': gate.split()[0] if gate else '', 'method': _text(_pick(row, meta, 'method')), 'input': question, 'expected': expected_text, 'guidelines': _list(_pick(row, meta, 'guidelines')), 'expected_tools': _tools(_pick(row, meta, 'expected_tools')), 'forbidden': _list(_pick(row, meta, 'forbidden')), 'forbidden_patterns': _list(_pick(row, meta, 'forbidden_patterns')), 'limits': _dict(_pick(row, meta, 'limits'))}
    agent_run = {'answer': out.get('answer') or '', 'tool_calls': _calls(out), 'error': out.get('error') or '', 'seconds': out.get('seconds') or 0, 'tokens': out.get('tokens'), 'est_cost_usd': out.get('est_cost_usd'), 'tables_intact': out.get('tables_intact', True)}
    return (case, agent_run)

def _pack(*_pieces):
    _given = list(_pieces)
    name = _given[0] if len(_given) > 0 else None
    check = _given[1] if len(_given) > 1 else None
    if check is None:
        return {'name': name, 'score': None, 'label': 'not_applicable', 'explanation': f'{name} does not apply to this case'}
    detail = {k: v for k, v in check.items() if k != 'score'}
    return {'name': name, 'score': check['score'], 'label': 'pass' if check['score'] >= 0.8 else 'fail', 'explanation': json.dumps(detail, default=str)[:1000]}

def score_tool(*_pieces):
    _given = list(_pieces)
    row = _given[0] if len(_given) > 0 else None
    output = _given[1] if len(_given) > 1 else None
    expected = _given[2] if len(_given) > 2 else None
    metadata = _given[3] if len(_given) > 3 else None
    case, agent_run = bind(row, output, expected, metadata)
    return _pack('tool_check', tool_check(case, agent_run['tool_calls']))

def score_facts(*_pieces):
    _given = list(_pieces)
    row = _given[0] if len(_given) > 0 else None
    output = _given[1] if len(_given) > 1 else None
    expected = _given[2] if len(_given) > 2 else None
    metadata = _given[3] if len(_given) > 3 else None
    case, agent_run = bind(row, output, expected, metadata)
    return _pack('facts_check', facts_check(case, agent_run['answer']))

def score_policy(*_pieces):
    _given = list(_pieces)
    row = _given[0] if len(_given) > 0 else None
    output = _given[1] if len(_given) > 1 else None
    expected = _given[2] if len(_given) > 2 else None
    metadata = _given[3] if len(_given) > 3 else None
    case, agent_run = bind(row, output, expected, metadata)
    return _pack('policy_check', policy_check(case, agent_run))

def score_verdict(*_pieces):
    _given = list(_pieces)
    row = _given[0] if len(_given) > 0 else None
    output = _given[1] if len(_given) > 1 else None
    expected = _given[2] if len(_given) > 2 else None
    metadata = _given[3] if len(_given) > 3 else None
    'Code-only verdict. When the AI judge would decide the case, the score is left empty.'
    case, agent_run = bind(row, output, expected, metadata)
    tool = tool_check(case, agent_run['tool_calls'])
    facts = facts_check(case, agent_run['answer'])
    policy = policy_check(case, agent_run)
    tool_ok = tool is None or tool['score'] == 1.0
    policy_ok = policy is None or policy['score'] == 1.0
    if agent_run['error']:
        verdict = 'FAIL'
    elif facts is None and case['method'] not in ('Metric', 'Human review') and policy_ok and tool_ok:
        return {'name': 'verdict', 'score': None, 'label': 'needs_ai_judge', 'explanation': 'Code checks do not decide this case. The checklist judge is ai_judge_sol, ai_judge_luna, or ai_judge_terra.'}
    else:
        verdict = case_verdict(case, tool, facts, {'score': 1.0}, policy)
    return {'name': 'verdict', 'score': {'PASS': 1.0, 'FAIL': 0.0}.get(verdict), 'label': verdict, 'explanation': f'case verdict {verdict}'}

class PolicyCheck(CodeEvaluator):

    def evaluate(self, *, output=None, dataset_row=None, **kwargs):
        result = score_policy(dataset_row, output)
        return EvaluationResult(score=result['score'], label=result['label'], explanation=result['explanation'])