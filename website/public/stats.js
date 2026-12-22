// All events are from a fixed vocabulary. Never transmit URLs, search text or file contents.
(() => {
  if (!/^https?:$/.test(location.protocol)) return;
  const key = 'sl-site-v1';
  const choice = document.getElementById('stats-choice');
  const blocked = navigator.doNotTrack === '1' || navigator.globalPrivacyControl === true;
  const read = () => { try { return localStorage.getItem(key); } catch { return null; } };
  const save = value => { try { localStorage.setItem(key, value); } catch {} };
  let disabled = blocked || read() === 'off';
  let id = '';
  const refresh = () => {
    choice.hidden = false;
    choice.disabled = blocked;
    choice.textContent = blocked ? '已遵循浏览器的隐私偏好' : disabled ? '开启访问统计' : '关闭访问统计';
  };
  choice.onclick = () => {
    disabled = !disabled;
    save(disabled ? 'off' : '');
    id = '';
    refresh();
    if (!disabled) send('pv');
  };
  window.addEventListener('storage', e => {
    if (e.key === key) { disabled = blocked || e.newValue === 'off'; id = ''; refresh(); }
  });
  refresh();
  const campaign = new URLSearchParams(location.search).get('utm_source')?.toLowerCase();
  let host = '';
  try { host = new URL(document.referrer).hostname; } catch {}
  const source = ['xiaohongshu','xhs','rednote'].includes(campaign) || /(^|\.)xiaohongshu\.com$/.test(host)
    ? 'xhs' : campaign === 'github' || /(^|\.)github\.com$/.test(host) ? 'github'
    : campaign === 'wechat' || host === 'mp.weixin.qq.com' ? 'wechat'
    : /(^|\.)(google|baidu|bing|sogou)\.(com|cn|com\.hk)$/.test(host) ? 'search'
    : host === location.hostname ? 'site' : host ? 'other' : 'direct';
  function send(event) {
    if (disabled || document.prerendering) return;
    try {
      if (!id) {
        const [exp, value] = (read() || '').split('.');
        id = +exp > Date.now() && /^[a-f0-9]{32}$/.test(value) ? value :
          Array.from(crypto.getRandomValues(new Uint8Array(16)), x=>x.toString(16).padStart(2,'0')).join('');
        if (value !== id) save((Date.now()+2592000000)+'.'+id);
      }
      fetch('./admin/event.php', {
        method: 'POST', headers: {'Content-Type':'application/json'},
        credentials:'omit', referrerPolicy:'strict-origin', keepalive:true,
        body:JSON.stringify({id, event, source})
      }).catch(()=>{});
    } catch {} // The page and direct download must also work on a static host.
  }
  if (document.prerendering) document.addEventListener('prerenderingchange', ()=>send('pv'),{once:true});
  else send('pv');
  const played = new WeakSet();
  document.addEventListener('playing', e => {
    if (e.target.tagName === 'VIDEO' && !played.has(e.target)) {
      played.add(e.target);
      send('play');
    }
  }, true);
  document.addEventListener('submit',e=>{ if(e.target.id==='searchbar') send('search'); },true);
  document.addEventListener('click', e => {
    const target=e.target.closest('button,a');
    if (!target) return;
    if (target.matches('a[download]')) send('download');
    else if (target.matches('.mirrors a:first-child')) send('backup');
    else if (target.matches('#pet,[data-pet]')) send('pet');
    else if (target.hasAttribute('data-ai')) send('ai');
    else if (target.matches('[data-doc],[data-zoom]')) send('preview');
    else if (target.hasAttribute('data-copy')) send('markdown');
    else {
      const tab = target.dataset.page ?? target.dataset.jump;
      if(tab !== undefined) send(['search','compare','markdown','translate','pet'][+tab]);
    }
  }, true);
})();
