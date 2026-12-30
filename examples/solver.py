"""Reference adapter: merge neighbouring identical levels without changing a tick.

Usage: python examples/solver.py request.json candidate.json
This is a data format example. It does not model a display, read USB or launch the app.
"""
import argparse
from pathlib import Path
import copy
import json


def coalesce(wave, limit):
    out = []
    for level, width in wave:
        if isinstance(width, bool) or not isinstance(width, int) or not 1 <= width <= limit:
            raise ValueError("invalid width")
        if out and out[-1][0] == level:
            joined = min(limit - out[-1][1], width)
            out[-1][1] += joined
            width -= joined
        if width:
            out.append([level, width])
    return out


def solve(request):
    if request.get('schema') != 'hueleaf.solver.request/1':
        raise ValueError('expected a solver request')
    project = copy.deepcopy(request['project'])
    for group in project['groups']:
        group['wave'] = coalesce(group['wave'], request['capabilities']['maxPhaseWidth'])
    return {'schema': 'hueleaf.solver.candidate/1', 'rev': request['rev'],
            'requestId': request['requestId'], 'project': project}


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('request', type=Path)
    cli.add_argument('output', type=Path)
    args = cli.parse_args()
    result = solve(json.loads(args.request.read_text(encoding='utf-8-sig')))
    with args.output.open('x', encoding='utf-8') as dest:
        json.dump(result, dest, ensure_ascii=False, indent=2)
        dest.write('\n')
