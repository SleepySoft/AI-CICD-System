/**
 * 层4 的浏览器驱动：真 Chrome（headless）走一遍初始化向导。
 *
 * 只做两件事：驱动页面、把观察结果写成 JSON 让 pytest 断言。
 * 用 CDP 直接执行页面 JS（click / 读文本），不依赖 puppeteer。
 *
 *   node wizard-e2e.mjs --base http://127.0.0.1:PORT --code CODE --out result.json
 */
import { spawn } from 'node:child_process'
import { createServer } from 'node:net'
import { existsSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

function fail(message) {
  console.error(`[e2e] ${message}`)
  process.exit(3)
}

function args() {
  const map = {}
  for (let i = 2; i < process.argv.length; i += 2) map[process.argv[i].replace(/^--/, '')] = process.argv[i + 1]
  if (!map.base || !map.code) fail('需要 --base 与 --code')
  return map
}

function browserPath() {
  if (process.env.CICD_E2E_BROWSER) {
    if (!existsSync(process.env.CICD_E2E_BROWSER)) fail(`浏览器不存在：${process.env.CICD_E2E_BROWSER}`)
    return process.env.CICD_E2E_BROWSER
  }
  const candidates = [
    process.env.PROGRAMFILES && `${process.env.PROGRAMFILES}\\Google\\Chrome\\Application\\chrome.exe`,
    process.env['PROGRAMFILES(X86)'] && `${process.env['PROGRAMFILES(X86)']}\\Google\\Chrome\\Application\\chrome.exe`,
    process.env.LOCALAPPDATA && `${process.env.LOCALAPPDATA}\\Google\\Chrome\\Application\\chrome.exe`,
    '/usr/bin/google-chrome',
    '/usr/bin/chromium',
  ].filter(Boolean)
  for (const candidate of candidates) if (existsSync(candidate)) return candidate
  fail('未找到 Chrome；可用 CICD_E2E_BROWSER 指定')
}

async function freePort() {
  return await new Promise((done, reject) => {
    const server = createServer()
    server.on('error', reject)
    server.listen(0, '127.0.0.1', () => {
      const address = server.address()
      server.close(() => done(address.port))
    })
  })
}

async function waitForDevtools(port) {
  for (let attempt = 0; attempt < 120; attempt += 1) {
    try {
      const response = await fetch(`http://127.0.0.1:${port}/json/version`)
      if (response.ok) return
    } catch { /* 继续等 */ }
    await new Promise((done) => setTimeout(done, 100))
  }
  fail('Chrome DevTools 启动超时')
}

class Cdp {
  constructor(socket) {
    this.socket = socket
    this.serial = 0
    this.pending = new Map()
    socket.addEventListener('message', (event) => {
      const payload = JSON.parse(event.data)
      const waiter = this.pending.get(payload.id)
      if (!waiter) return
      this.pending.delete(payload.id)
      if (payload.error) waiter.reject(new Error(payload.error.message))
      else waiter.resolve(payload.result)
    })
  }

  static async open(url) {
    const socket = new WebSocket(url)
    await new Promise((resolve, reject) => {
      socket.addEventListener('open', resolve, { once: true })
      socket.addEventListener('error', () => reject(new Error('CDP 连接失败')), { once: true })
    })
    return new Cdp(socket)
  }

  send(method, params = {}) {
    const id = ++this.serial
    this.socket.send(JSON.stringify({ id, method, params }))
    return new Promise((resolve, reject) => this.pending.set(id, { resolve, reject }))
  }

  async evaluate(expression) {
    const result = await this.send('Runtime.evaluate', {
      expression, awaitPromise: true, returnByValue: true,
    })
    if (result.exceptionDetails) {
      throw new Error(`页面脚本执行失败：${result.exceptionDetails.text} ${result.exceptionDetails.exception?.description ?? ''}`)
    }
    return result.result?.value
  }
}

async function newPage(devtoolsPort, url) {
  for (let attempt = 0; attempt < 20; attempt += 1) {
    const response = await fetch(`http://127.0.0.1:${devtoolsPort}/json/new?${encodeURIComponent(url)}`, { method: 'PUT' })
    if (response.ok) {
      const target = await response.json()
      return target.webSocketDebuggerUrl
    }
    await new Promise((done) => setTimeout(done, 100))
  }
  fail('无法打开新标签页')
}

async function main() {
  const options = args()
  const profileDir = mkdtempSync(join(tmpdir(), 'cicd-e2e-'))
  const devtoolsPort = await freePort()
  const browser = spawn(browserPath(), [
    '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
    `--remote-debugging-port=${devtoolsPort}`, `--user-data-dir=${profileDir}`,
    '--window-size=1280,900', 'about:blank',
  ], { stdio: 'ignore' })

  const cleanup = () => {
    try { browser.kill('SIGKILL') } catch { /* ignore */ }
    try { rmSync(profileDir, { recursive: true, force: true }) } catch { /* ignore */ }
  }
  process.on('exit', cleanup)

  const result = { trace: [], errors: [], checks: [], plan: null, run: null }
  const sleep = (ms) => new Promise((done) => setTimeout(done, ms))

  try {
    await waitForDevtools(devtoolsPort)
    const page = await Cdp.open(await newPage(devtoolsPort, 'about:blank'))
    await page.send('Page.enable')
    await page.send('Page.navigate', { url: `${options.base}/setup#code=${encodeURIComponent(options.code)}` })

    const title = async () => (await page.evaluate(`document.querySelector('#title')?.textContent ?? ''`)).trim()
    const primaryReady = async () => !!await page.evaluate(
      `(() => { const n = document.querySelector('#next'); return !!n && !n.disabled && !document.querySelector('#content.busy') })()`)

    async function waitTitle(name, timeout = 20000) {
      const started = Date.now()
      while (Date.now() - started < timeout) {
        if (await title() === name) return
        await sleep(150)
      }
      const actual = await title()
      const body = await page.evaluate(`document.querySelector('#content')?.innerText?.slice(0, 500) ?? ''`)
      fail(`等待「${name}」超时，当前是「${actual}」：${body}`)
    }

    async function clickNext() {
      for (let attempt = 0; attempt < 200; attempt += 1) {
        if (await primaryReady()) break
        await sleep(100)
      }
      const before = await title()
      await page.evaluate(`document.querySelector('#next').click()`)
      result.trace.push({ from: before, at: Date.now() })
    }

    // 0 欢迎 → 1 预检
    await waitTitle('欢迎')
    await clickNext()
    await waitTitle('环境预检')
    result.checks = await page.evaluate(
      `[...document.querySelectorAll('.check')].map(x => ({ status: x.className.replace('check','').trim(), text: x.innerText.trim() }))`)
    // 1 → 2 部署方案
    await clickNext()
    await waitTitle('部署方案')

    // 2 选 chronicler-only（不需要 Docker），→ 3 基础配置
    await page.evaluate(`document.querySelector('[data-profile="chronicler-only"]').click()`)
    await sleep(200)
    await clickNext()
    await waitTitle('基础配置')

    // 3 填可选的旧版后缀，系统会在生成计划时创建会话密钥
    result.emptyLegacyDomain = await page.evaluate(`(() => {
      const domain = document.querySelector('[data-value="BASE_DOMAIN"]')
      domain.closest('details').open = true
      const emptyLegacyDomain = domain.value === ''
      domain.value = 'e2e.localhost.test'
      document.querySelector('[data-target="INIT_ADMIN_PASSWORD"].generate').click()
      return emptyLegacyDomain
    })()`)
    await sleep(300)
    result.secrets = await page.evaluate(`({
      sessionInput: !!document.querySelector('[data-secret="CHRONICLER_SECRET"]'),
      admin: !!document.querySelector('[data-secret="INIT_ADMIN_PASSWORD"]').value,
      domain: document.querySelector('[data-value="BASE_DOMAIN"]').value,
    })`)
    await clickNext()
    await waitTitle('组件配置')

    // 4 无组件 → 直接生成计划
    await clickNext()
    await waitTitle('计划确认')
    result.plan = await page.evaluate(`({
      summary: document.querySelector('.success-box')?.innerText?.trim() ?? '',
      actions: [...document.querySelectorAll('.timeline .action')].map(x => x.innerText.trim()),
    })`)
    if (!/计划已生成/.test(result.plan.summary)) fail(`计划页没有出现「计划已生成」：${result.plan.summary}`)

    // 5 → 6 执行（chronicler-only：persist + admin + finalize）
    await clickNext()
    await waitTitle('执行部署', 30000)

    const deadline = Date.now() + 60000
    while (Date.now() < deadline) {
      if (await title() === '完成') break
      await sleep(400)
    }
    result.run = await page.evaluate(`({
      title: document.querySelector('#title').textContent.trim(),
      lead: document.querySelector('#content .lead')?.innerText?.trim() ?? '',
      steps: [...document.querySelectorAll('.timeline .action')].map(x => x.innerText.trim()),
    })`)

    result.errors = await page.evaluate(
      `[...document.querySelectorAll('.error, #toast')].map(x => x.innerText.trim()).filter(Boolean)`)
    writeFileSync(options.out, JSON.stringify(result, null, 2), 'utf8')
    if (result.run.title !== '完成') fail(`执行没有走到完成页：${JSON.stringify(result.run)}`)
  } finally {
    cleanup()
  }
}

main().catch((error) => fail(error.message))
