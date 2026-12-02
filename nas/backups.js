'use strict';
'require view';
'require poll';
'require rpc';

const status = rpc.declare({ object: 'astrill.backups', method: 'status', reject: true });

return view.extend({
    handleSaveApply: null, handleSave: null, handleReset: null,
    render: function() {
        const health = E('strong', { role: 'status' });
        const last = E('p'), attempt = E('p');
        async function refresh() {
            try {
                const s = await status();
                const time = t => new Date(t * 1000).toLocaleString();
                health.textContent = !s.enabled ? _('Schedule disabled') : s.missed ? _('Nightly backup overdue')
                    : s.error ? _('Backup needs attention') : s.running ? _('Backup operation in progress')
                    : s.success ? _('Backup up to date') : _('Waiting for first backup');
                last.textContent = s.success ? _('Last successful backup: %s').format(time(s.success)) : _('No completed backup recorded.');
                attempt.textContent = s.error ? time(s.attempt) + ' · ' + s.error : '';
            } catch (err) {
                health.textContent = _('Backup status unavailable');
                last.textContent = attempt.textContent = '';
            }
        }
        refresh(); poll.add(refresh, 30);
        return E('div', {}, [E('h2', {}, _('NAS backups')), E('section', { 'class': 'cbi-section' }, [
            E('h3', {}, _('Drive1 → Drive2')), health, last, attempt,
            E('p', {}, _('Nightly at 02:00 router time. Missed or failed copies retry every 30 minutes.'))
        ])]);
    }
});
