"""Find reference cases for a short Chinese video brief."""
from app.paths import RESOURCES_DIR

import argparse
import json
import re
import sys
from pathlib import Path


def normalize(text):
    return re.sub(r'[\W_]+', '', text.casefold())


def find_cases(cases, idea, limit):
    brief = normalize(idea)
    ranked = []
    for case in cases:
        matches = {}
        for topic, terms in case['signals'].items():
            hits = [term for term in terms if normalize(term) in brief]
            if hits:
                matches[topic] = hits
        if matches:
            reference = {key: value for key, value in case.items() if key != 'signals'}
            ranked.append({**reference, 'matched_topics': matches})
    ranked.sort(key=lambda case: len(case['matched_topics']), reverse=True)
    return ranked[:limit]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('idea', help='一句话描述拍摄想法')
    parser.add_argument('--limit', type=int, default=2)
    args = parser.parse_args()
    if args.limit < 1 or not normalize(args.idea):
        parser.error('请输入拍摄想法，且 --limit 至少为 1')
    path = RESOURCES_DIR / 'fashion_cases.json'
    cases = json.loads(path.read_text(encoding='utf-8'))
    matches = find_cases(cases, args.idea, args.limit)
    sys.stdout.reconfigure(encoding='utf-8')
    print(json.dumps({'idea': args.idea, 'cases': matches}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
