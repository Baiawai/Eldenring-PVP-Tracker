// Country names follow the selected interface language; flags are bundled locally.
window.appendIpCountry = function(container, code) {
    if (typeof code !== 'string' || !/^[A-Z]{2}$/.test(code)) return;
    let name = code;
    try { name = new Intl.DisplayNames([document.documentElement.lang || 'fr'], {type:'region'}).of(code) || code; } catch (_) {}
    const span = document.createElement('span');
    span.className = 'ip-country';
    const flag = document.createElement('img');
    flag.src = '/static/flags/' + code.toLowerCase() + '.svg';
    flag.alt = '';
    flag.addEventListener('error', function() { flag.hidden = true; });
    span.append(flag, document.createTextNode(name));
    container.append(span);
};

// Country picker shared with the tracker. Use bundled SVGs so flags also work on Windows.
window.createCountryFilter = function(host, options) {
    const root = document.createElement('details');
    root.className = 'country-filter';
    root.dataset.countryFilter = '';
    root.dataset.steamCopy = '';
    const trigger = document.createElement('summary');
    const choices = document.createElement('div');
    choices.className = 'country-filter-options';
    root.append(trigger, choices);
    host.appendChild(root);
    let signature = '';
    let selected = '';
    const name = code => {
        if (!code) return options.allLabel();
        try { return new Intl.DisplayNames([options.locale()], {type:'region'}).of(code) || code; }
        catch (_) { return code; }
    };
    function contents(node, code) {
        node.replaceChildren();
        if (code) {
            const flag = document.createElement('img');
            flag.src = options.flagsPath + code.toLowerCase() + '.svg';
            flag.alt = '';
            flag.width = 24;
            flag.height = 18;
            flag.addEventListener('error', () => { flag.hidden = true; });
            node.appendChild(flag);
        }
        const text = document.createElement('span');
        text.textContent = name(code);
        node.appendChild(text);
    }
    function close(focus) {
        root.open = false;
        if (focus) trigger.focus({preventScroll:true});
    }
    root.addEventListener('keydown', event => {
        if (event.key === 'Escape' && root.open) {
            event.preventDefault();
            event.stopPropagation();
            close(true);
        } else if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
            event.preventDefault();
            root.open = true;
            const buttons = Array.from(choices.children);
            const index = buttons.indexOf(document.activeElement);
            const next = event.key === 'Home' ? 0 : event.key === 'End' ? buttons.length - 1 :
                event.key === 'ArrowDown' ? Math.min(index + 1, buttons.length - 1) : index < 0 ? buttons.length - 1 : Math.max(index - 1, 0);
            buttons[next]?.focus();
        }
    });
    document.addEventListener('pointerdown', event => { if (!root.contains(event.target)) close(false); });
    root.addEventListener('focusout', event => { if (!root.contains(event.relatedTarget)) close(false); });
    return {
        close: () => close(false),
        update(codes, value) {
            selected = /^[A-Z]{2}$/.test(value || '') ? value : '';
            const countries = [...new Set(codes.filter(code => typeof code === 'string' && /^[A-Z]{2}$/.test(code)))];
            countries.sort((a, b) => name(a).localeCompare(name(b), options.locale(), {sensitivity:'base'}));
            const nextSignature = JSON.stringify([countries, options.locale(), options.label(), options.allLabel()]);
            if (signature !== nextSignature) {
                const focused = choices.contains(document.activeElement) ? document.activeElement.dataset.country : null;
                const scroll = choices.scrollTop;
                choices.replaceChildren();
                ['', ...countries].forEach(code => {
                    const button = document.createElement('button');
                    button.type = 'button';
                    button.dataset.country = code;
                    contents(button, code);
                    button.addEventListener('click', () => {
                        close(true);
                        if (selected !== code) options.onChange(code);
                    });
                    choices.appendChild(button);
                });
                signature = nextSignature;
                if (focused !== null) Array.from(choices.children).find(button => button.dataset.country === focused)?.focus({preventScroll:true});
                choices.scrollTop = scroll;
            }
            contents(trigger, selected);
            trigger.setAttribute('aria-label', options.label() + ' : ' + name(selected));
            choices.setAttribute('aria-label', options.label());
            choices.setAttribute('role', 'group');
            Array.from(choices.children).forEach(button => button.setAttribute('aria-pressed', String(button.dataset.country === selected)));
        }
    };
};
