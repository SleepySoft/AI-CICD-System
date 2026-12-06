const stages=[['welcome','欢迎'],['preflight','环境预检'],['profile','部署方案'],['config','基础配置'],['components','组件配置'],['plan','计划确认'],['execute','执行部署'],['complete','完成']];
let state={step:0,ready:false,busy:false,status:null,catalog:null,draft:{profile:'recommended',selections:[],values:{},secrets:{}},pendingSecrets:{},preflight:null,plan:null,run:null,poll:null,stream:null,secretSummary:null,secretExportUsed:false};
const $=s=>document.querySelector(s);const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function api(path,opts={}){const r=await fetch(path,{headers:{'Content-Type':'application/json'},...opts});if(!r.ok){let m=r.statusText;try{m=(await r.json()).detail||m}catch{}throw Error(m)}return r.json()}
function toast(m){const n=$('#toast');n.textContent=m;n.classList.add('show');setTimeout(()=>n.classList.remove('show'),2500)}
function secret(n=32,type='token'){const pools=type==='password'?['ABCDEFGHJKLMNPQRSTUVWXYZ','abcdefghijkmnopqrstuvwxyz','23456789','-_.!@']:type==='hex'?['0123456789abcdef']:['ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789-_'];const all=pools.join(''),bytes=new Uint32Array(n);crypto.getRandomValues(bytes);const chars=pools.map((pool,i)=>pool[bytes[i]%pool.length]);for(let i=chars.length;i<n;i++)chars.push(all[bytes[i]%all.length]);for(let i=chars.length-1;i>0;i--){const j=bytes[i]% (i+1);[chars[i],chars[j]]=[chars[j],chars[i]]}return chars.join('')}
async function boot() {
  try {
    state.status = await api('/api/setup/status');
    const code = new URLSearchParams(location.hash.slice(1)).get('code');
    if (code && !state.status.closed) {
      await api('/api/setup/unlock', {method: 'POST', body: JSON.stringify({code})});
      toast('初始化会话已解锁');
    }
    if (code) history.replaceState(null, '', location.pathname + location.search);
    try {
      state.draft = {...state.draft, ...await api('/api/setup/draft')};
      state.lanOrigin = state.draft.lan_origin;
      state.savedPorts = state.draft.port_values;
      state.savedValues = state.draft.component_values;
    } catch (error) {
      if (state.status.closed) throw Error('请先从 Chronicler 首页登录管理员账号，再打开部署配置向导。');
      throw error;
    }
    state.catalog = await api('/api/setup/catalog');
    if (state.status.active_run_id) {
      state.step = 6;
      await loadRun(state.status.active_run_id);
    } else if (state.status.closed) {
      state.step = 2;
      const requested = new URLSearchParams(location.search).get('component');
      const component = state.catalog.components.find(entry => entry.name === requested);
      if (component && !component.error && !component.dependency_only &&
          component.platforms.includes(state.catalog.platform)) {
        state.draft.profile = 'custom';
        state.draft.selections = [component.name];
        state.step = 4;
      }
    }
    state.ready = true;
    render();
  } catch (error) {
    showError(error);
  }
}
function nav(){const ol=$('#steps');ol.innerHTML=stages.map((x,i)=>`<li data-num="${i+1}" class="${i===state.step?'active':i<state.step?'done':''}">${x[1]}</li>`).join('');const back=$('#back');back.style.visibility=state.step===0||state.step>=6?'hidden':'visible';back.disabled=state.busy||!state.ready;$('#eyebrow').textContent=`步骤 ${state.step+1} / ${stages.length}`;$('#title').textContent=stages[state.step][1];$('#mode').textContent=state.status?.closed?'管理员设置中心':'首次设置'}
function render(){nav();const content=$('#content'),f=[welcome,preflight,profile,config,components,plan,execute,complete][state.step];content.classList.toggle('busy',state.busy);content.setAttribute('aria-busy',String(state.busy));content.innerHTML=f();const next=$('#next');next.style.display=state.step>=6?'none':'block';next.disabled=state.busy||!state.ready;next.textContent=state.busy?'处理中…':state.step===1&&state.preflight&&!state.preflight.ok?'重新检查':['开始检查','选择方案','继续配置','配置组件','生成计划','确认并执行'][state.step]||'继续';bind();bindPortPreview()}
function showBusy(){state.busy=true;const next=$('#next'),content=$('#content');next.disabled=true;next.textContent=state.step===1?'检查中…':'处理中…';$('#back').disabled=true;content.classList.add('busy');content.setAttribute('aria-busy','true')}
function welcome(){return `<div class="hero"><div class="symbol">◈</div><h2>用一个向导完成整套环境</h2><p class="lead" style="margin:auto">Chronicler 会先检查当前电脑，再让你选择需要的能力。任何实际变更都会先生成计划供确认；部署中断后可以继续。</p><div class="grid"><div class="card"><h3>安全配置</h3><p>秘密不会显示在计划、日志或诊断信息中。</p></div><div class="card"><h3>批量部署</h3><p>自动解析组件依赖，按正确顺序启动并检查。</p></div><div class="card"><h3>随时恢复</h3><p>每一步都会记录，刷新页面不会丢失进度。</p></div></div></div>`}
function preflight(){if(!state.preflight)return `<div class="hero"><h2>准备检查运行环境</h2><p class="lead" style="margin:auto">先检查安装目录、数据目录和组件声明。选择容器组件后，生成计划时才会检查 Docker。</p></div>`;return `<p class="lead">阻塞项必须修复后才能继续；警告项不会阻止生成计划。</p>${state.preflight.checks.map(x=>`<div class="check ${x.status}"><i>${x.status==='pass'?'✓':x.status==='warn'?'!':'×'}</i><div><b>${esc(x.name)}</b><div class="muted">${esc(x.message)}</div></div></div>`).join('')}`}
const profileData={"chronicler-only":['仅 Chronicler','本地账号与任务能力，不部署附加服务'],recommended:['推荐底座','代码托管、统一入口与认证等常用能力'],full:['完整底座','选择所有标记为完整方案的可用组件'],custom:['自定义','逐个选择需要部署的组件']};
function profile(){return `<p class="lead">先从使用场景出发选择。依赖组件会自动补齐，并在执行前解释原因。</p><div class="grid">${Object.entries(profileData).map(([k,v])=>`<div class="card selectable ${state.draft.profile===k?'selected':''}" data-profile="${k}"><h3>${v[0]}</h3><p>${v[1]}</p></div>`).join('')}</div>${state.draft.profile==='custom'?componentChoices():''}`}
function dependencySelection(){const byName=new Map(state.catalog.components.map(c=>[c.name,c])),explicit=new Set(state.draft.selections.filter(name=>!byName.get(name)?.dependency_only)),requiredBy=new Map();state.draft.selections=[...explicit];function visit(name,root,path=new Set()){const c=byName.get(name);if(!c||path.has(name))return;const next=new Set(path);next.add(name);for(const dep of c.depends_on||[]){if(!requiredBy.has(dep))requiredBy.set(dep,new Set());requiredBy.get(dep).add(root);visit(dep,root,next)}}for(const name of explicit)visit(name,name);return{explicit,requiredBy}}
function componentChoices(){const {explicit,requiredBy}=dependencySelection(),groups=new Map();for(const c of state.catalog.components.filter(c=>!c.dependency_only)){const group=c.group||'其他';if(!groups.has(group))groups.set(group,[]);groups.get(group).push(c)}const sections=[...groups].map(([group,list])=>`<h3 class="section-title">${esc(group)}</h3><div class="grid">${list.map(c=>{const automatic=requiredBy.has(c.name)&&!explicit.has(c.name),selected=explicit.has(c.name)||automatic,reason=automatic?`<span class="tag">依赖自动加入：${esc([...requiredBy.get(c.name)].join('、'))}</span>`:'';return `<label class="card selectable ${selected?'selected':''}"><input style="width:auto" type="checkbox" data-component="${c.name}" ${selected?'checked':''} ${c.error||automatic?'disabled':''}> <b>${c.name}</b>${reason}<p>${c.error?esc(c.error):esc(c.description||`约 ${c.resources?.memory_mb||'?'} MB 内存`)}</p></label>`}).join('')}</div>`).join('');const autoGroups=new Map();for(const c of state.catalog.components.filter(c=>c.dependency_only&&requiredBy.has(c.name))){const group=c.group||'基础服务';if(!autoGroups.has(group))autoGroups.set(group,[]);autoGroups.get(group).push(c)}const automatic=autoGroups.size?`<h3 class="section-title">自动依赖</h3><p class="lead">以下服务由所选能力依赖，无需单独选择，取消所有使用者后会自动移除。</p>${[...autoGroups].map(([group,list])=>`<h4>${esc(group)}</h4><div class="grid">${list.map(c=>`<div class="card selected"><b>${c.name}</b><span class="tag">${esc([...requiredBy.get(c.name)].join('、'))} 需要</span><p>${esc(c.description||'基础依赖')}</p></div>`).join('')}</div>`).join('')}`:'';return `<p class="lead">按能力分组选择即可；所需数据库、缓存和统一入口会自动补齐并锁定。</p>${sections}${automatic}`}
function config() {
  const values = state.draft.values;
  const entrance = state.lanOrigin
    ? `<div><label>Nginx 局域网入口</label><input value="${esc(state.lanOrigin)}" readonly>
         <div class="muted">地址和端口在 Nginx 组件中配置。</div></div>`
    : '<div><label>Nginx 局域网入口</label><div class="muted">选择 Nginx 组件后，可填写服务器 IPv4 和统一端口。</div></div>';
  if (state.status.closed && state.draft.profile === 'custom') {
    return `<div class="form-grid">${entrance}
      <div><label>外置数据根目录</label><input value="${esc(values.DATA_ROOT || '')}" readonly></div>
      </div><p class="muted">本次仅保存所选组件及计划中列出的依赖配置。全局设置可在「仅 Chronicler」方案中调整。</p>`;
  }
  const signingKey = state.draft.secrets?.CHRONICLER_SECRET
    ? '已配置会话签名密钥，继续使用现有值。'
    : '会话签名密钥会在生成计划时自动创建。';
  return `<div class="form-grid">
    ${entrance}
    <div><label>时区</label><input data-value="TZ" value="${esc(values.TZ||'Asia/Shanghai')}"><div class="muted">用于日志、任务时间和组件容器时间。</div></div>
    <div><label>外置数据根目录</label><input data-value="DATA_ROOT" value="${esc(values.DATA_ROOT||'')}" readonly><div class="muted">由服务启动配置决定，必须与部署目录分离。</div></div>
  </div>
  ${state.status.closed ? '' : initialAdminFields()}
  <p class="muted">${signingKey}</p>
  <details class="card">
    <summary>旧版子域名配置</summary>
    <label>域名后缀（可选）</label>
    <input data-value="BASE_DOMAIN" data-omit-empty value="${esc(values.BASE_DOMAIN||'')}" placeholder="例如 example.test">
    <div class="muted">仅旧版子域名路由及依赖该路由的组件使用。Nginx 的局域网 IP 入口使用上面的地址和端口。</div>
  </details>`;
}

function initialAdminFields() {
  return `<h3 class="section-title">本地恢复管理员</h3><div class="form-grid"><div><label>管理员用户名</label><input data-secret="INIT_ADMIN_USERNAME" value="${esc(state.pendingSecrets.INIT_ADMIN_USERNAME??'admin')}"><div class="muted">Chronicler 本地管理员账号；即使外部统一认证故障，也可用于恢复。</div></div><div><label>管理员密码（至少 8 位）</label><input data-secret="INIT_ADMIN_PASSWORD" type="password" value="${esc(state.pendingSecrets.INIT_ADMIN_PASSWORD??'')}" minlength="8" ${state.draft.secrets?.INIT_ADMIN_PASSWORD ? "" : "required"} placeholder="${state.draft.secrets?.INIT_ADMIN_PASSWORD ? "已填写；留空保持" : "输入或自动生成"}"><button class="secondary generate" data-target="INIT_ADMIN_PASSWORD" data-length="20" data-generate="password" style="margin-top:7px">自动生成 20 位</button> <button class="secondary reveal" data-target="INIT_ADMIN_PASSWORD" style="margin-top:7px">显示</button><div class="muted">登录 Chronicler 的人类账号密码，请保存到密码管理器。</div></div></div>`
}
function selectedComponents(){if(state.draft.profile==='chronicler-only')return [];let names=new Set(state.draft.profile==='custom'?state.draft.selections:state.catalog.components.filter(c=>c.profiles?.includes(state.draft.profile)).map(c=>c.name));let changed=true;while(changed){changed=false;for(const c of state.catalog.components)if(names.has(c.name))for(const d of c.depends_on||[])if(!names.has(d)){names.add(d);changed=true}}return state.catalog.components.filter(c=>names.has(c.name))}
const secretTypes={password:'账号密码','client-secret':'应用间认证秘密','encryption-key':'数据加密密钥','api-token':'API 认证令牌','access-key':'访问口令'},rotationRisks={low:['可独立轮换',''],coordinated:['需同步轮换','warn'],critical:['初始化后勿改','block']};
function components() {
  const list = selectedComponents();
  if (!list.length) return '<div class="hero"><h2>无需附加组件配置</h2></div>';
  const portPreview = list.some(component => component.fields?.some(field => field.kind === 'port'))
    ? `<div class="card"><b>宿主端口预检</b>
      <button class="secondary" type="button" id="check-ports">重新检查</button>
      <p class="muted" id="port-preview-status" role="status"></p></div>` : '';
  return portPreview + list.map(component => {
    const fields = component.fields || [];
    const inputs = fields.filter(field => field.secret_input !== 'auto');
    const automatic = fields.filter(field => field.secret_input === 'auto');
    const details = automatic.length ? `<details class="card"><summary>系统秘密（${automatic.length} 项）</summary>
      ${automatic.map(field => {
        const status = state.draft.secrets?.[field.key] ? '已设置，继续使用' : field.required ? '生成计划时自动创建' : '可选，当前未设置';
        return `<p><b>${esc(field.label || field.key)}</b> · ${status}<br><span class="muted">${esc(field.help)}</span></p>`;
      }).join('')}
    </details>` : '';
    return `<div class="section-title"><h3>${esc(component.name)}</h3>
      <span class="tag">${component.depends_on?.length ? '依赖 ' + esc(component.depends_on.join('、')) : '无依赖'}</span>
      <p class="muted">${esc(component.description || '')}</p></div>
      ${inputs.length ? `<div class="form-grid">${inputs.map(fieldHtml).join('')}</div>` : '<p class="muted">无需手动填写</p>'}
      ${details}`;
  }).join('');
}
function fieldHtml(field) {
  const isSecret = field.kind === 'secret';
  const label = esc(field.label || field.key);
  const configured = state.draft.secrets?.[field.key];
  const risk = rotationRisks[field.rotation_risk] || ['', ''];
  const value = isSecret ? state.pendingSecrets[field.key] ?? ''
    : state.draft.values?.[field.key] ?? state.savedPorts?.[field.key] ?? state.savedValues?.[field.key] ?? field.default ?? '';
  const type = isSecret ? 'password' : ['integer', 'port'].includes(field.kind) ? 'number' : 'text';
  const limits = field.kind === 'port' ? 'min="1" max="65535" step="1"'
    : `${field.min !== undefined ? `min="${esc(field.min)}"` : ''} ${field.max !== undefined ? `max="${esc(field.max)}"` : ''}`;
  const placeholder = configured ? '已设置；留空保持'
    : !isSecret ? '请输入' : field.allow_generate === false ? '输入已有凭据' : '输入密码或点击生成';
  const generate = isSecret && field.allow_generate !== false
    ? `<button class="secondary generate" data-target="${field.key}" data-length="${field.generate_length}" data-generate="${esc(field.generate)}" style="margin-top:7px">自动生成 ${field.generate_length} 位</button>` : '';
  return `<div><label>${label}${field.required ? ' *' : ''}
    ${isSecret ? `<span class="tag">${esc(secretTypes[field.secret_type] || '秘密')}</span><span class="tag ${risk[1]}">${esc(risk[0])}</span>` : ''}</label>
    <input ${isSecret ? 'data-secret' : 'data-value'}="${field.key}" data-label="${label}" type="${type}" value="${esc(value)}"
      placeholder="${placeholder}" ${field.required && !(isSecret && configured) ? 'required' : ''}
      ${field.pattern ? `pattern="${esc(field.pattern)}"` : ''} ${limits}>
    ${generate}
    ${isSecret ? `<button class="secondary reveal" data-target="${field.key}" style="margin-top:7px">显示</button>` : ''}
    <div class="muted">${esc(field.help || '')}</div>
    ${field.kind === 'port' ? `<div class="muted" data-port-feedback="${esc(field.key)}"></div>` : ''}</div>`;
}

function bindPortPreview() {
  const button = $('#check-ports');
  if (!button) return;
  const status = $('#port-preview-status');
  const feedback = new Map([...document.querySelectorAll('[data-port-feedback]')]
    .map(element => [element.dataset.portFeedback, element]));
  const fields = selectedComponents().flatMap(component => component.fields || []);
  const portKeys = new Set(fields.filter(field => field.kind === 'port')
    .flatMap(field => [field.key, field.bind_address_key]).filter(Boolean));
  const inputs = [...document.querySelectorAll('[data-value]')]
    .filter(input => portKeys.has(input.dataset.value));
  let timer;
  let revision = 0;

  function schedule(delay) {
    const current = ++revision;
    clearTimeout(timer);
    status.textContent = '正在检查计划中的端口和宿主机占用…';
    feedback.forEach(element => { element.textContent = ''; });
    timer = setTimeout(async () => {
      if (!status.isConnected) return;
      try {
        const values = Object.fromEntries(inputs.map(input => [input.dataset.value, input.value]));
        const {checks} = await api('/api/setup/preflight/ports', {method: 'POST', body: JSON.stringify({
          profile: state.draft.profile, selections: state.draft.selections, values,
        })});
        if (!status.isConnected || current !== revision) return;
        const blocked = checks.filter(item => item.status === 'block').length;
        const warnings = checks.filter(item => item.status === 'warn').length;
        status.textContent = blocked ? `${blocked} 个端口需要调整，请查看下方字段。`
          : warnings ? `${warnings} 个端口无法完成预检，请查看下方字段。`
          : '端口预检通过。确认执行前会再次检查。';
        for (const check of checks) {
          const element = feedback.get(check.field_key);
          if (!element) continue;
          element.textContent = check.message;
          element.className = check.status === 'block' ? 'error' : 'muted';
        }
      } catch (error) {
        if (status.isConnected && current === revision) status.textContent = error.message;
      }
    }, delay);
  }

  button.onclick = () => schedule(0);
  inputs.forEach(input => input.addEventListener('input', () => schedule(400)));
  schedule(0);
}
function secretSummaryHtml(){if(state.secretSummary)return `<div class="card credential-summary"><b>凭据摘要（本页关闭后不再显示）</b><p class="muted">页面只列出账号和登录口令，密码仅显示首尾字符。</p>${state.secretSummary.filter(item=>item.kind!=='secret').map(x=>`<div class="credential-row"><span>${esc(x.component)} · ${esc(x.label)}</span><strong>${esc(x.display_value)}</strong></div>`).join('')}</div>`;if(state.secretExportUsed)return `<div class="check warn"><i>!</i><div><b>一次性导出机会已使用</b><div class="muted">为防止秘密反复回显，不能再次导出。请使用刚下载的文件。</div></div></div>`;return `<div class="card"><b>保存账号和密码</b><p class="muted">页面显示登录凭据的摘要。一次性明文备份也包含系统生成的密钥和令牌。</p><button class="secondary export-secrets" style="margin-top:10px">查看登录凭据并下载备份</button></div>`}
function plan(){if(!state.plan)return `<div class="hero"><h2>准备生成执行计划</h2><p class="lead" style="margin:auto">系统会固定当前选择和环境快照，列出每一个即将执行的动作。</p></div>`;const components=state.plan.components.map(c=>{const reason=c.reason==='explicit'?'用户选择':c.reason==='profile'?'方案包含':`依赖自动加入：${c.reason.replace('dependency-of:','')}`;return `<div class="card"><b>${esc(c.name)}</b><span class="tag">${esc(reason)}</span><p>${c.depends_on?.length?`依赖 ${esc(c.depends_on.join('、'))}`:'无前置依赖'}</p></div>`}).join('');return `<div class="success-box"><b>计划已生成</b><div>摘要 ${state.plan.plan_hash.slice(0,12)} · ${state.plan.components.length} 个组件 · ${state.plan.actions.length} 个动作</div></div><h3 class="section-title">一次性凭据备份</h3>${secretSummaryHtml()}<h3 class="section-title">组件与依赖来源</h3><div class="grid">${components||'<div class="card"><b>仅 Chronicler</b><p>不部署附加组件</p></div>'}</div><h3 class="section-title">执行步骤</h3><div class="timeline">${state.plan.actions.map(a=>`<div class="action"><b>${esc(a.label)}</b><small>${esc(a.component||'Chronicler')}</small></div>`).join('')}</div>`}
function execute(){if(!state.run)return `<div class="hero"><h2>正在启动部署</h2></div>`;const done=state.run.steps.filter(x=>['success','skipped'].includes(x.status)).length,failed=['failed','canceled'].includes(state.run.status);return `<p class="lead">已完成 ${done} / ${state.run.steps.length}。关闭页面不会终止部署。</p>${failed?`<div class="error"><b>部署未完成</b><div>${esc(state.run.events.at(-1)?.message||'请查看失败步骤')}</div><button class="primary retry-run" style="margin-top:10px">重试失败步骤</button> <button class="secondary edit-config" style="margin-top:10px">返回配置</button></div>`:''}${state.run.status==='running'?'<button class="secondary cancel-run">取消部署</button>':''}<div class="timeline">${state.run.steps.map(s=>`<div class="action ${s.status}"><b>${esc((s.component?s.component+' · ':'')+s.phase)}</b><small>${esc(s.status)}${s.error_summary?' — '+esc(s.error_summary):''}</small></div>`).join('')}</div><h3 class="section-title">运行日志</h3>${state.run.events.slice(-12).map(e=>`<div class="muted">${new Date(e.at*1000).toLocaleTimeString()} · ${esc(e.message)}</div>`).join('')}`}
function complete(){return `<div class="hero"><div class="symbol">✓</div><h2>初始化完成</h2><p class="lead" style="margin:auto">配置和组件已验证。请重启 Chronicler，使全部进程级配置生效；再次访问时将进入正常登录页。</p><button class="primary" onclick="location.href='/'" style="margin-top:22px">前往 Chronicler</button></div>`}
function collect(){document.querySelectorAll('[data-value]').forEach(x=>{if(x.hasAttribute('data-omit-empty')&&!x.value.trim()){delete state.draft.values[x.dataset.value];return}state.draft.values[x.dataset.value]=x.type==='number'?Number(x.value):x.value});const secrets={};document.querySelectorAll('[data-secret]').forEach(x=>{if(x.value){secrets[x.dataset.secret]=x.value;state.pendingSecrets[x.dataset.secret]=x.value}else delete state.pendingSecrets[x.dataset.secret]});document.querySelectorAll('[data-value],[data-secret]').forEach(x=>{if(!x.checkValidity())throw Error(`${x.dataset.label||x.dataset.value||x.dataset.secret}：${x.validationMessage}`)});return secrets}
async function save(stage){const secrets=collect();state.draft=await api('/api/setup/draft',{method:'PUT',body:JSON.stringify({...state.draft,stage,secrets})})}
async function next(){if(state.busy||!state.ready)return;const step=state.step;let error=null;showBusy();try{if(step===0){state.step=1}else if(step===1){state.preflight=await api('/api/setup/preflight');if(!state.preflight.ok){toast('请按下方提示解决阻塞项后重新检查');return}state.step=2}else if(step===2){await save('config');state.step=3}else if(step===3){await save('components');state.step=4}else if(step===4){await save('plan');state.plan=await api('/api/setup/plan',{method:'POST'});state.step=5}else if(step===5){const r=await api(`/api/setup/plans/${state.plan.id}/execute`,{method:'POST'});state.step=6;await loadRun(r.run_id)}}catch(e){error=e}finally{state.busy=false;render();if(error)showError(error)}}
function startStream(id){if(state.stream)return;state.stream=new EventSource(`/api/setup/runs/${id}/events`);state.stream.onmessage=()=>loadRun(id,false);state.stream.onerror=()=>{state.stream?.close();state.stream=null}}
async function loadRun(id,start=true){clearTimeout(state.poll);try{state.run=await api(`/api/setup/runs/${id}`);render();if(state.run.status==='success'){state.stream?.close();state.stream=null;state.step=7;render()}else if(state.run.status==='running'){if(start)startStream(id);state.poll=setTimeout(()=>loadRun(id,false),3000)}}catch(e){try{const s=await api('/api/setup/status');if(s.closed){state.stream?.close();state.step=7;render();return}}catch{}showError(e)}}
async function exportSecrets(){if(state.busy||state.secretExportUsed)return;if(!confirm('这是本次初始化唯一一次显示和导出完整凭据的机会。请确认当前屏幕安全，并准备好立即保存下载文件。'))return;showBusy();let error=null;try{const result=await api('/api/setup/secrets/export',{method:'POST'});const payload={generated_at:result.generated_at,warning:result.warning,credentials:result.entries.map(({display_value,...item})=>item)},blob=new Blob([JSON.stringify(payload,null,2)],{type:'application/json'}),url=URL.createObjectURL(blob),link=document.createElement('a');link.href=url;link.download=`chronicler-credentials-${new Date().toISOString().replace(/[:.]/g,'-')}.json`;document.body.appendChild(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);state.secretSummary=result.entries.filter(item=>item.kind!=='secret').map(({value,...item})=>item);state.secretExportUsed=true;toast('凭据已下载；请立即移入密码管理器')}catch(e){error=e}finally{state.busy=false;render();if(error)showError(error)}}
function bind(){document.querySelectorAll('[data-profile]').forEach(x=>x.onclick=()=>{state.draft.profile=x.dataset.profile;render()});document.querySelectorAll('[data-component]').forEach(x=>x.onchange=()=>{state.draft.selections=[...document.querySelectorAll('[data-component]:checked:not(:disabled)')].map(y=>y.dataset.component);render()});document.querySelectorAll('.generate').forEach(x=>x.onclick=e=>{e.preventDefault();const input=document.querySelector(`[data-secret="${x.dataset.target}"]`),length=Number(x.dataset.length)||32;input.value=secret(length,x.dataset.generate);toast(`已生成 ${length} 位秘密，请按字段说明妥善保管`)});document.querySelectorAll('.reveal').forEach(x=>x.onclick=e=>{e.preventDefault();const input=document.querySelector(`[data-secret="${x.dataset.target}"]`),show=input.type==='password';input.type=show?'text':'password';x.textContent=show?'隐藏':'显示'});document.querySelector('.export-secrets')?.addEventListener('click',exportSecrets);document.querySelector('.cancel-run')?.addEventListener('click',async()=>{await api(`/api/setup/runs/${state.run.id}/cancel`,{method:'POST'});toast('已请求取消')});document.querySelector('.retry-run')?.addEventListener('click',async()=>{const r=await api(`/api/setup/runs/${state.run.id}/retry`,{method:'POST'});state.stream=null;await loadRun(r.run_id)});document.querySelector('.edit-config')?.addEventListener('click',()=>{state.stream?.close();state.stream=null;state.plan=null;state.step=3;render()})}
function showError(e){toast(e.message);const c=$('#content');if(c)c.insertAdjacentHTML('afterbegin',`<div class="error">${esc(e.message)}</div>`)}
$('#next').onclick=next;$('#back').onclick=()=>{if(!state.busy&&state.ready&&state.step>0){state.step--;render()}};boot();
