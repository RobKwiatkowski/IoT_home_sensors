const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')

const html = fs.readFileSync(path.join(__dirname, '..', 'index.html'), 'utf8')
const script = html.match(/<script>([\s\S]+)<\/script>/)[1]

/** Create a minimal DOM element for the dashboard tests. */
function node() {
  const children = []
  return {
    children,
    style: {setProperty() {}},
    hidden: true,
    append(...items) { children.push(...items) },
    prepend(item) { children.unshift(item) },
    replaceChildren() { children.length = 0 },
    setAttribute() {},
    getContext() { return new Proxy({}, {get: () => () => {}}) }
  }
}

/** Run the dashboard script with fake API responses and capture its rendered elements. */
async function start(sensors, sources, measurements) {
  const elements = new Map()
  const requests = []
  const document = {
    hidden: false,
    querySelector(selector) {
      if (!elements.has(selector)) elements.set(selector, node())
      return elements.get(selector)
    },
    createElement: node,
    addEventListener() {}
  }
  const metadata = {
    name: 'Stacja', location: 'Poddasze', timezone: 'Europe/Warsaw',
    sensors, sources, stale_after_seconds: 90,
    dashboard: {refresh_seconds: 12, history: [{hours: 6, window_minutes: 3}]},
    calculations: {
      dew_point: {enabled: true}, absolute_humidity: {enabled: false},
      pressure_trend: {enabled: false}
    }
  }
  const intervals = []
  const context = {
    document, window: {}, devicePixelRatio: 1, AbortSignal,
    clearInterval() {},
    setInterval(callback, ms) { intervals.push(callback); return ms },
    async fetch(url) {
      requests.push(url)
      const json = url === '/api/v1/device' ? metadata
        : url.endsWith('/latest') ? {measurements, calculated: {
          dew_point: 11, dew_point_margin: 11.46, dew_point_margin_status: 'normal'
        }}
        : {start: 0, end: Math.floor(Date.now() / 60_000), rows: []}
      return {ok: true, json: async () => json}
    }
  }
  vm.createContext(context)
  vm.runInContext(script, context)
  await new Promise(resolve => setImmediate(resolve))
  return {elements, requests, context, intervals}
}

/** Check dynamic tabs, temperature comparisons and sensor availability messages. */
async function main() {
  const stamp = new Date().toISOString()
  const aht20 = {id: 'pokoj', name: 'Pokój', type: 'aht20', enabled: true, metrics: ['temperature', 'humidity']}
  const bh1750 = {id: 'swiatlo', name: 'Światło', type: 'bh1750', enabled: false, metrics: ['illuminance']}
  const measurements = {pokoj: {timestamp: stamp, temperature: 22.5, humidity: 48.3}}
  const minimal = await start([aht20, bh1750], {temperature: 'pokoj', humidity: 'pokoj'}, measurements)
  assert.equal(minimal.elements.get('#device').textContent, 'Stacja · Poddasze')
  assert.deepEqual(minimal.elements.get('#tabs').children.map(button => button.textContent),
                   ['Temperatura', 'Wilgotność'])
  assert.match(minimal.elements.get('#chart-title').textContent, /3 min/)
  assert.match(minimal.elements.get('#sensor-status').textContent, /Wyłączone: Światło/)
  assert.match(minimal.elements.get('#state').textContent, /Pomiary aktualne/)
  assert.equal(minimal.elements.get('#diff').hidden, true)
  assert.equal(vm.runInContext("calculated.get('dew_point_margin').number.textContent", minimal.context), '11,5 °C')
  assert.equal(vm.runInContext('marginStatus.textContent', minimal.context), '🟢 Normalny')
  vm.runInContext("summary.dew_point_margin=2.2;summary.dew_point_margin_status='alarm';cards()", minimal.context)
  assert.equal(vm.runInContext('marginStatus.textContent', minimal.context), '🔴 Wysokie ryzyko kondensacji')
  vm.runInContext("summary.dew_point_margin=2.7;summary.dew_point_margin_status='warning';cards()", minimal.context)
  assert.equal(vm.runInContext('marginStatus.textContent', minimal.context), '🟡 Podwyższone ryzyko kondensacji')
  vm.runInContext('summary.dew_point_margin=null;summary.dew_point_margin_status=null;cards()', minimal.context)
  assert.equal(vm.runInContext("calculated.get('dew_point_margin').number.textContent", minimal.context), '—')
  assert.equal(vm.runInContext('marginStatus.textContent', minimal.context), 'Brak danych')
  assert.ok(minimal.requests.some(url => url.includes('sensor=pokoj&metric=temperature&hours=6&since=0')))
  assert.ok(!minimal.requests.some(url => url.includes('swiatlo')))

  const lm75a = {id: 'drugi', name: 'Drugi', type: 'lm75a', enabled: true, metrics: ['temperature']}
  const dual = await start([aht20, lm75a], {temperature: 'drugi', humidity: 'pokoj'},
                           {...measurements, drugi: {timestamp: stamp, temperature: 24}})
  assert.equal(dual.elements.get('#diff').hidden, false)
  assert.equal(dual.elements.get('#diff').children[0].textContent, 'Różnice względem Drugi')
  assert.match(dual.elements.get('#diff').children[1].textContent, /-1,50 °C/)
  assert.equal(vm.runInContext("dash('drugi:temperature').length", dual.context), 0)
  assert.ok(vm.runInContext("dash('pokoj:temperature').length", dual.context) > 0)

  const partial = await start([aht20, lm75a, bh1750], {temperature: 'pokoj'}, measurements)
  assert.match(partial.elements.get('#state').textContent, /Część czujników/)
  assert.match(partial.elements.get('#sensor-status').textContent, /Brak świeżych danych: Drugi/)
  assert.match(partial.elements.get('#sensor-status').textContent, /Wyłączone: Światło/)
}

main().catch(error => {
  console.error(error)
  process.exitCode = 1
})
