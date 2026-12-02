'use strict';
'require view';
'require rpc';
'require poll';
'require ui';

const status = rpc.declare({ object: 'astrill.gateway', method: 'status', reject: true });
const start = rpc.declare({ object: 'network.interface.astrill', method: 'up', reject: true });
const stop = rpc.declare({ object: 'network.interface.astrill', method: 'down', reject: true });

function volume(raw) {
    if (raw == null) return '—';
    let n = Number(raw), unit = 0;
    const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];
    while (n >= 1024 && unit < units.length - 1) { n /= 1024; unit++; }
    return n.toFixed(unit ? 1 : 0) + ' ' + units[unit];
}

function rate(bps) {
    if (bps == null) return '—';
    if (bps < 1000) return Math.round(bps) + ' bit/s';
    if (bps < 1e6) return (bps / 1000).toFixed(1) + ' kbit/s';
    return (bps / 1e6).toFixed(2) + ' Mbit/s';
}

function trafficChart() {
    const period = 300000;
    const downColor = '#087f83', upColor = '#ba5517';
    const canvas = E('canvas', { 'aria-hidden': 'true', style: 'width:100%;height:155px;display:block' });
    const down = E('strong', {}, '—'), up = E('strong', {}, '—');
    const message = E('small', {}, _('Waiting for two readings…'));
    const samples = [];
    let previous = null;

    function paint(now) {
        const w = Math.max(canvas.clientWidth, 180), h = 155;
        const dpr = window.devicePixelRatio || 1;
        canvas.width = Math.round(w * dpr);
        canvas.height = Math.round(h * dpr);
        const ctx = canvas.getContext('2d');
        if (!ctx) return;
        ctx.scale(dpr, dpr);
        const x = t => 4 + (1 - (now - t) / period) * (w - 8);
        const max = Math.max(1000, ...samples.map(p => Math.max(p.down, p.up)));
        const y = value => 120 - 94 * value / max;
        ctx.font = '12px system-ui, sans-serif';
        ctx.fillStyle = getComputedStyle(canvas).color;
        ctx.fillText(rate(max), 4, 14);
        ctx.fillText(_('5 min ago'), 4, 147);
        ctx.textAlign = 'right';
        ctx.fillText(_('Now'), w - 4, 147);
        ctx.strokeStyle = '#89999c';
        ctx.globalAlpha = 0.4;
        [26, 73, 120].forEach(pos => {
            ctx.beginPath(); ctx.moveTo(4, pos); ctx.lineTo(w - 4, pos); ctx.stroke();
        });
        ctx.globalAlpha = 1;
        for (const key of ['down', 'up']) {
            ctx.strokeStyle = key === 'down' ? downColor : upColor;
            ctx.setLineDash(key === 'down' ? [] : [5, 3]);
            ctx.lineWidth = 2;
            // Draw the mean rate across the interval that contributed its bytes.
            ctx.beginPath();
            for (const sample of samples) {
                ctx.moveTo(Math.max(4, x(sample.start)), y(sample[key]));
                ctx.lineTo(x(sample.end), y(sample[key]));
            }
            ctx.stroke();
        }
    }

    function sample(s) {
        const now = performance.now();
        while (samples.length && samples[0].end <= now - period) samples.shift();
        const rx = Number(s && s.received), tx = Number(s && s.sent);
        const valid = s && s.running && s.received != null && s.sent != null &&
            Number.isSafeInteger(rx) && Number.isSafeInteger(tx) && rx >= 0 && tx >= 0;
        const elapsed = previous ? now - previous.time : 0;
        let current;
        if (valid && previous && s.server === previous.server && rx >= previous.rx && tx >= previous.tx &&
            elapsed > 0 && elapsed <= 15000) {
            current = { start: previous.time, end: now,
                down: (rx - previous.rx) * 8000 / elapsed, up: (tx - previous.tx) * 8000 / elapsed };
            samples.push(current);
        }
        previous = valid ? { rx, tx, time: now, server: s.server } : null;
        down.textContent = rate(current && current.down);
        up.textContent = rate(current && current.up);
        message.textContent = current ? '' : valid ? _('Waiting for two readings…') : _('Waiting for tunnel counters…');
        paint(now);
    }

    const legend = (text, value, color, line) => E('span', {
        style: 'display:inline-block;margin:0 1.5em .5em 0;border-bottom:3px ' + line + ' ' + color
    }, [text + ' ', value]);
    return { sample, element: E('section', { 'class': 'cbi-section' }, [
        E('h3', {}, _('Live tunnel traffic')),
        E('div', {}, [legend(_('Download'), down, downColor, 'solid'), legend(_('Upload'), up, upColor, 'dashed')]),
        canvas, message
    ]) };
}

function healthPanel() {
    const check = rpc.declare({ object: 'astrill.gateway', method: 'health', reject: true });
    const run = E('button', { type: 'button', 'class': 'btn' }, _('Run health check'));
    const save = E('button', { type: 'button', 'class': 'btn', disabled: true }, _('Save report'));
    const summary = E('p', { 'aria-live': 'polite' });
    const results = E('ul');
    let report = '';

    run.addEventListener('click', async function() {
        run.disabled = save.disabled = true;
        results.replaceChildren();
        report = '';
        summary.textContent = _('Checking router…');
        try {
            const s = await check();
            const handshakeHelp = {
                down: _('Start the tunnel.'), waiting: _('Open a site from the LAN, then check again.'),
                stale: _('Generate LAN traffic and check the selected server.'),
                clock: _('Check the router clock.')
            };
            const rows = [
                [_('WAN link'), s.wan === 'true', s.wan === 'false' ? _('Check the WAN cable and DHCP lease.') : _('Check the WAN interface in LuCI.')],
                [_('WireGuard handshake'), s.handshake === 'recent', handshakeHelp[s.handshake] || _('Check tunnel status.')],
                [_('VPN default route'), s.route === true, _('Start the tunnel and check routing table 51820.')],
                [_('LAN policy rule'), s.policy === true, _('Check the LAN interface rule for table 51820.')],
                [_('Installed configuration'), s.baseline === 'match', s.baseline === 'changed' ?
                    _('Settings have changed. Review network, firewall and DHCP edits.') : _('The install baseline is unavailable.')]
            ];
            const time = new Date();
            const lines = [];
            for (const [name, ok, hint] of rows) {
                const result = ok ? _('OK') : _('Review');
                lines.push(name + ' — ' + result + (ok ? '' : '. ' + hint));
                results.appendChild(E('li', {}, [E('strong', {}, name), ' — ' + result + (ok ? '' : '. ' + hint)]));
            }
            summary.textContent = _('%d of 5 checks passed').format(rows.filter(r => r[1]).length) + ' · ' + time.toLocaleTimeString();
            report = ['Astrill gateway', time.toISOString(), ...lines].join('\n') + '\n';
            save.disabled = false;
        } catch (error) {
            summary.textContent = _('Check unavailable. Confirm your LuCI login and update the dashboard on the router.');
        } finally {
            run.disabled = false;
        }
    });

    save.addEventListener('click', function() {
        if (!report) return;
        const url = URL.createObjectURL(new Blob([report], { type: 'text/plain;charset=utf-8' }));
        const link = E('a', { href: url, download: 'astrill-health.txt' });
        document.body.appendChild(link);
        link.click();
        link.remove();
        window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    });
    return E('section', { 'class': 'cbi-section' }, [E('h3', {}, _('Gateway health')), run, ' ', save, summary, results]);
}

return view.extend({
    handleSaveApply: null, handleSave: null, handleReset: null,

    render: function() {
        const fields = {};
        const traffic = trafficChart();
        const heading = E('h3', { 'aria-live': 'polite' }, _('Reading tunnel status…'));
        const detail = E('p');
        const toggle = E('button', { 'type': 'button', 'class': 'btn cbi-button-action', disabled: true });
        let running = false, changing = false, generation = 0;

        const rows = [
            ['server', _('VPN server')], ['dns', _('Client DNS')],
            ['handshake', _('Last handshake')], ['received', _('Received')], ['sent', _('Sent')]
        ].map(function(entry) {
            fields[entry[0]] = E('div', { 'class': 'td' }, '—');
            return E('div', { 'class': 'tr' }, [E('div', { 'class': 'td left' }, entry[1]), fields[entry[0]]]);
        });

        function refresh() {
            const request = ++generation;
            return status().then(function(s) {
                if (request !== generation) return;
                traffic.sample(s);
                running = !!s.running;
                const age = s.age;
                heading.textContent = !running ? _('Tunnel stopped') : age == null ? _('Waiting for handshake')
                    : age >= 0 && age <= 180 ? _('Recent handshake') : _('Check tunnel connectivity');
                detail.textContent = running ? _('Confirm the VPN exit IP from a device on this LAN.')
                    : _('With the installed firewall settings, LAN devices lose internet access while the tunnel is stopped.');
                fields.server.textContent = s.server || '—';
                fields.dns.textContent = s.dns || '—';
                fields.handshake.textContent = age == null ? '—' : age < 0 ? _('Check router clock')
                    : age < 60 ? _('%d seconds ago').format(age) : _('%d minutes ago').format(Math.floor(age / 60));
                fields.received.textContent = volume(s.received);
                fields.sent.textContent = volume(s.sent);
                toggle.textContent = running ? _('Stop tunnel') : _('Start tunnel');
                toggle.disabled = changing || !L.hasViewPermission() || !s.server;
            }).catch(function() {
                if (request !== generation) return;
                traffic.sample(null);
                heading.textContent = _('Status unavailable');
                detail.textContent = _('Check your router connection and LuCI login. This page retries automatically.');
                Object.values(fields).forEach(function(cell) { cell.textContent = '—'; });
                toggle.disabled = true;
            });
        }

        toggle.addEventListener('click', async function() {
            if (changing || toggle.disabled) return;
            if (running && !window.confirm(_('Stop Astrill? Devices on this LAN will lose internet access.'))) return;
            changing = true;
            toggle.disabled = true;
            try {
                await (running ? stop() : start());
            } catch (error) {
                ui.addNotification(null, E('p', {}, _('Tunnel command failed. Check your login and try again.')), 'error');
            } finally {
                changing = false;
                await refresh();
            }
        });

        refresh();
        poll.add(refresh, 5);
        return E('div', {}, [
            E('h2', {}, _('Astrill VPN')),
            E('div', { 'class': 'cbi-section' }, [heading, detail, E('div', { 'class': 'table' }, rows)]),
            E('div', { 'class': 'cbi-page-actions' }, [toggle]),
            traffic.element, healthPanel()
        ]);
    }
});
