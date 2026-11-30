"""Generate the app and optional local website FAQ from the reviewed catalog.

Usage: python application/tools/sync_faq.py [--website PATH] [--check]
No network calls, application imports, user databases or server restarts.
"""
from __future__ import annotations

import argparse
import html
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def read(path):
    return path.read_text(encoding='utf-8')


def marked(source, start, end, replacement):
    if source.count(start) != 1 or source.count(end) != 1:
        raise ValueError('FAQ source markers changed')
    before, rest = source.split(start, 1)
    _, after = rest.split(end, 1)
    return before + start + '\n' + replacement + '\n' + end + after


def faq_html(source, values, order, indent):
    items = ['\n' + indent + '<details class="faq-item"><summary data-i18n="faq_q_' + number + '">' +
             html.escape(values['faq_q_' + number], quote=False) + '</summary><p data-i18n="faq_a_' + number + '">' +
             html.escape(values['faq_a_' + number], quote=False) + '</p></details>' for number in order]
    updated, count = re.subn(r'(<div class="faq-list">).*?(\n\s*</div>)',
                            lambda match: match[1] + ''.join(items) + match[2], source, flags=re.S)
    if count != 1:
        raise ValueError('Expected one FAQ list')
    return updated


def outputs(website=None):
    catalog = json.loads(read(ROOT / 'application/locales/faq.json'))
    order, languages = catalog['order'], catalog['languages']
    if len(set(order)) != len(order) or not all(re.fullmatch(r'\d{2}', item) for item in order):
        raise ValueError('Invalid FAQ order')
    keys = {f'faq_{kind}_{number}' for number in order for kind in ('q', 'a')}
    for language, values in languages.items():
        if set(values) != keys or not all(isinstance(value, str) and value.strip() for value in values.values()):
            raise ValueError('Incomplete FAQ: ' + language)
    packs_path = ROOT / 'application/locales/ui_packs.json'
    packs = json.loads(read(packs_path))
    if set(languages) != set(packs) | {'fra'}:
        raise ValueError('FAQ languages differ from the interface')
    for code, pack in packs.items():
        pack['modern'].update(languages[code])
    result = {
        packs_path: json.dumps(packs, ensure_ascii=False, indent=2) + '\n',
        ROOT / 'static/ui-packs.js': 'window.ELDEN_UI_PACKS = ' + compact(packs) + ';\n',
        ROOT / 'templates/index.html': faq_html(read(ROOT / 'templates/index.html'), languages['fra'], order, '                    '),
    }
    renderer = '''    const faqFrench = FRENCH;
    const faqOrder = ORDER;
    const faqList = document.querySelector('.faq-list');
    if (faqList) {
        faqOrder.forEach(function (number) {
            const questionKey = 'faq_q_' + number, answerKey = 'faq_a_' + number;
            let question = faqList.querySelector('[data-i18n="' + questionKey + '"]');
            let item = question && question.closest('.faq-item');
            if (!item) {
                item = document.createElement('details'); item.className = 'faq-item';
                question = document.createElement('summary'); question.dataset.i18n = questionKey;
                item.appendChild(question);
            }
            let answer = item.querySelector('[data-i18n="' + answerKey + '"]');
            if (!answer) {
                answer = document.createElement('p'); answer.dataset.i18n = answerKey;
                item.appendChild(answer);
            }
            for (const [node, key] of [[question, questionKey], [answer, answerKey]]) {
                node.textContent = faqFrench[key]; node.dataset.i18nFr = faqFrench[key];
            }
            faqList.appendChild(item);
        });
    }'''.replace('FRENCH', compact(languages['fra'])).replace('ORDER', compact(order))
    app_script = ROOT / 'static/ui-i18n.js'
    source = read(app_script)
    start, end = '    // BEGIN SHARED FAQ', '    // END SHARED FAQ'
    if start not in source:
        begin = source.index('    // Keep the FAQ current')
        finish = source.index('    // Keep the community link', begin)
        source = source[:begin] + start + '\n' + end + '\n' + source[finish:]
    result[app_script] = marked(source, start, end, renderer)
    if website:
        website = website.resolve(strict=True)
        assets = website / 'public/assets'
        site_packs_path = assets / 'ui-packs.json'
        site_packs = json.loads(read(site_packs_path))
        if set(site_packs) != set(packs):
            raise ValueError('Website languages differ from the app')
        for code, pack in site_packs.items():
            pack['modern'].update(languages[code])
        result[site_packs_path] = compact(site_packs) + '\n'
        template = website / 'resources/views/components/faq.blade.php'
        result[template] = faq_html(read(template), languages['eng'], order, '    ')
        script = assets / 'site.js'
        result[script] = marked(read(script), '  // BEGIN SHARED FAQ', '  // END SHARED FAQ',
                                '  Object.assign(fr, ' + compact(languages['fra']) + ');')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--website', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    generated = outputs(args.website)
    for path, content in generated.items():
        if args.check:
            if not path.is_file() or read(path) != content:
                raise SystemExit(str(path) + ' is out of date; run sync_faq.py')
        elif not path.is_file() or read(path) != content:
            path.write_text(content, encoding='utf-8', newline='\n')
    if args.website:
        command = [sys.executable, str(args.website.resolve() / 'scripts/build-site-packs.py')]
        if args.check:
            command.append('--check')
        subprocess.run(command, check=True)
    print('FAQ catalogs and rendered copies are synchronized.')


if __name__ == '__main__':
    main()
