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

return view.extend({
    handleSaveApply: null, handleSave: null, handleReset: null,

    render: function() {
        const fields = {};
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
            E('div', { 'class': 'cbi-page-actions' }, [toggle])
        ]);
    }
});
