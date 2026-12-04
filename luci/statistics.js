'use strict';
'require view';
'require rpc';
'require poll';

const status = rpc.declare({ object: 'astrill.statistics', method: 'status', reject: true });
const reasons = {online: _('Online'), 'wan-down': _('WAN link down'), 'tunnel-down': _('Tunnel interface down'),
    'vpn-unreachable': _('VPN probes unreachable (WAN link up)'), unknown: _('Unavailable')};
function bytes(value) {
    if (value == null) return '—';
    const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];
    let i = 0;
    while (value >= 1024 && i < units.length - 1) { value /= 1024; i++; }
    return value.toFixed(i ? 1 : 0) + ' ' + units[i];
}
function stamp(value) { return value ? new Date(value * 1000).toLocaleString() : '—'; }
function ms(value) { return value == null ? '—' : value.toFixed(1) + ' ms'; }
function table(headings, rows, empty) {
    if (!rows.length) return E('p', {}, empty);
    return E('table', { 'class': 'table' }, [
        E('thead', {}, E('tr', {}, headings.map(h => E('th', {scope:'col'}, h)))),
        E('tbody', {}, rows.map(row => E('tr', {}, row.map(v => E('td', {}, String(v))))))
    ]);
}
function panel(title, parts) {
    return E('section', {'class': 'cbi-section'}, [E('h3', {}, title), ...parts]);
}
const sqmName = mode => ({cake: 'CAKE', 'other/off': _('Other / off'), unknown: _('Unknown')})[mode] || '—';

return view.extend({
    handleSaveApply: null, handleSave: null, handleReset: null,
    render: function() {
        const time = E('p', {'role':'status'}), usage = E('div'), performance = E('div');
        const outages = E('div'), storage = E('div');
        const period = E('select', {'aria-label':_('Usage period')}, [
            E('option', {value:'today'}, _('Today')), E('option', {value:'week'}, _('This week')),
            E('option', {value:'month'}, _('This month'))
        ]);
        let data;
        function drawUsage() {
            if (!data) return;
            const rows = data.periods[period.value] || [];
            const dailyOpen = usage.querySelector('details')?.open;
            const up = rows.reduce((sum, row) => sum + row.up, 0);
            const down = rows.reduce((sum, row) => sum + row.down, 0);
            usage.replaceChildren(E('p', {}, _('All devices') + ' · ↑ ' + bytes(up) + ' · ↓ ' + bytes(down)), table([_('Device'), _('Last IP'), _('Upload'), _('Download')],
                rows.map(r => [r.name ? r.name + ' · ' + r.id : r.id, r.ip, bytes(r.up), bytes(r.down)]),
                _('No forwarded VPN traffic recorded for this period.')),
                E('details', {}, [E('summary', {}, _('Daily totals for all devices')), table(
                    [_('Router date'), _('Upload'), _('Download')], data.daily.map(r => [r[0], bytes(r[1]), bytes(r[2])]),
                    _('No history yet.'))]));
            usage.querySelector('details').open = !!dailyOpen;
            if (!data.usageOK) usage.prepend(E('p', {}, _('Counters unavailable. Showing recorded totals.')));
        }
        period.addEventListener('change', drawUsage);
        async function refresh() {
            try {
                const s = await status();
                if (!s.at) { time.textContent = _('Waiting for the first sample…'); return; }
                time.textContent = (Date.now()/1000 - s.at > 150 ? _('Collector overdue. Last sample') : _('Last sample')) + ' · ' + stamp(s.at);
                if (s.checkpointOK === false) time.textContent += ' · ' + _('History save failed. Check boot drive space.');
                if (data && s.at === data.at) return;
                data = s;
                drawUsage();
                const recentOpen = performance.querySelector('details')?.open;
                performance.replaceChildren(
                    E('p', {}, _('Median VPN latency over the last 24 hours. Idle is below 1 Mbit/s. Busy is at least 5 Mbit/s of combined client traffic.')),
                    table([_('Probe IP'), _('Tunnel egress queue'), _('Idle median'), _('Busy median')],
                        s.latency.map(r => [r.target, sqmName(r.sqm), ms(r.idle) + ' (' + r.idleCount + ')', ms(r.busy) + ' (' + r.busyCount + ')']),
                        _('Waiting for an idle or busy sample.')),
                    E('details', {}, [E('summary', {}, _('Last 30 samples')), table(
                        [_('Time'), _('VPN round trip'), _('Client Mbit/s'), _('Queue')],
                        s.recent.slice().reverse().map(v => [stamp(v[0]), ms(v[2]), v[4] == null ? '—' : v[4], sqmName(v[5])]), '')]));
                performance.querySelector('details').open = !!recentOpen;
                outages.replaceChildren(E('p', {}, reasons[s.latest[1]] + ' · ' +
                    (s.monitored ? (100*s.online/s.monitored).toFixed(1) + '% ' + _('of observed samples online in the last 24 hours') : _('No observations'))),
                    table([_('From'), _('Until'), _('Duration'), _('Observation')],
                        s.events.map(e => [stamp(e.start), e.end == null ? _('Ongoing at last sample') : stamp(e.end),
                            Math.max(0, Math.round(((e.end ?? s.at)-e.start)/60)) + ' min' + (e.gap ? ' *' : ''), reasons[e.reason]]),
                        _('No outages recorded.')), E('small', {}, _('* Observation ended before recovery could be confirmed.')));
                storage.replaceChildren(E('p', {}, _('Last drive check') + ' · ' + stamp(s.diskAt)),
                    table([_('Drive'), _('Free / total'), _('SMART health'), _('Temperature'), _('Alerts')],
                        s.disks.map(d => [d.slot ? 'Drive' + d.slot : '—', bytes(d.free) + ' / ' + bytes(d.total),
                            d.smart == null ? _('Unavailable') : d.smart ? _('Passed') : _('Failed'),
                            d.temp == null ? '—' : d.temp + ' °C', d.warnings.length ? d.warnings.join(' · ') : _('None')]),
                        _('No NAS drives enrolled.')));
            } catch (_) { time.textContent = 'Statistics unavailable. Check your router connection.'; }
        }
        refresh(); poll.add(refresh, 30);
        return E('div', {}, [E('h2', {}, _('Router statistics')), time,
            panel(_('VPN usage by device'), [period, usage]), panel(_('Latency under load'), [performance]),
            panel(_('VPN availability'), [outages]), panel(_('NAS health'), [storage])]);
    }
});
