// Handoff 93 criterion 16, checked mechanically: no vendor, product, Pop,
// demand or fee id is written into the client (CLAUDE.md §No hardcoding of
// world behavior). Every id the client shows comes from the snapshot or from
// an event payload. Handoff 94 keeps the rule for filters and links (spec 60
// §Web client filters and World layout, Filter rules): the scan covers them.
// Handoff 96 criterion 10 keeps it for the container kinds: the kind of a row
// comes from the snapshot, and the container refs spec 60 §Container kinds
// names as contract tokens stand in `src/containers.ts` only.
// Handoff 103 keeps it for the Focus control, the canvas and `Open in Flows`:
// every node they name comes from the snapshot. The scan walks the source
// tree, so a file a later handoff adds is read without being listed here.
//
// The ids listed here are the ones the shipped configs and the test fixtures
// use. They are allowed in test files and under src/test/ only.

import { beforeAll, describe, expect, it } from 'vitest'

// The sources are read from disk. A Vite `?raw` import is not used: with
// `test.css` off, Vitest hands out every stylesheet as an empty string, so a
// scan of it would pass whatever the file holds. The Node modules are loaded
// by a computed name because the project carries no Node typings.
interface NodeFs {
  readFileSync(path: string, encoding: 'utf8'): string
  readdirSync(path: string, options: { withFileTypes: true }): { name: string; isDirectory(): boolean }[]
}
interface NodePath {
  dirname(path: string): string
  join(...parts: string[]): string
}
interface NodeUrl {
  fileURLToPath(url: string): string
}
const node = async <T>(name: string): Promise<T> => (await import(/* @vite-ignore */ `node:${name}`)) as T

const TEXT_FILE = /\.(?:[cm]?[jt]sx?|css|html|json|svg)$/

/** Every text file of the client, keyed `src/...` (and `index.html`). */
const sources: Record<string, string> = {}

beforeAll(async () => {
  const fs = await node<NodeFs>('fs')
  const path = await node<NodePath>('path')
  const url = await node<NodeUrl>('url')
  const srcDir = path.dirname(path.dirname(url.fileURLToPath(import.meta.url)))
  const walk = (dir: string, prefix: string): void => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name)
      const key = `${prefix}/${entry.name}`
      if (entry.isDirectory()) walk(full, key)
      else if (TEXT_FILE.test(entry.name)) sources[key] = fs.readFileSync(full, 'utf8')
    }
  }
  walk(srcDir, 'src')
  // The page that loads the client is client code too.
  sources['index.html'] = fs.readFileSync(path.join(path.dirname(srcDir), 'index.html'), 'utf8')
})

const isTestFile = (path: string) => /\.test\.tsx?$/.test(path) || path.startsWith('src/test/')

/** Ids of the default world, the other shipped configs and the pytest fixture. */
const WORLD_IDS = [
  // vendors
  'v1',
  'vendor_alpha',
  'vendor_beta',
  'vendor_scheme',
  'vendor_processor',
  'vendor_acquirer_row',
  'vendor_merchants_row',
  'vendor_funding_row',
  'vendor_qr_row',
  'vendor_proto_bank',
  // products
  'p1',
  'prod_prepaid_alpha',
  'prod_prepaid_beta',
  'prod_scheme_access',
  'prod_processor_services',
  'prod_acquiring',
  'prod_card_acceptance',
  'prod_bank_transfer',
  'prod_qr_acceptance',
  'prod_proto_bank_deposits',
  // Pops
  'pop1',
  'pop_main',
  'pop_qr',
  // pipeline profiles, regions, calendars
  'prepaid_card_pipeline',
  'prepaid_minimal',
  'scheme_access_pipeline',
  'processor_services_pipeline',
  'acquiring_pipeline',
  'card_acceptance_pipeline',
  'funding_rail_pipeline',
  'region_main',
  'region_gcc',
  'cal_global_default',
  'cal_gcc_fri_sat',
]

/** Ids of the invented world of src/test/harness.ts and of the test files. */
const FIXTURE_IDS = [
  'v_issuer',
  'v_scheme',
  'p_card',
  'p_scheme',
  'pop_a',
  'MAL_X',
  'card_profile',
  'inv_fee_1',
  'inv_sd_1',
  // handoff 94 store tests
  'inv_paid',
  'inv_c1',
  'p_other',
  'v_host',
  // handoff 95 store tests
  'p_ghost',
  'MAL_OTHER',
  'inv_late',
  // handoff 96 container-kind and Balances-row tests
  'v_bank',
  'p_bank',
  'v_rail',
  'p_rail',
  'pop_b',
  'p_unlisted',
  'p_shared',
  'v_gone',
  // handoff 103 Focus-list, layout and Open in Flows tests
  'v_north',
  'v_south',
  'p_shop',
  'p_late',
  'p_early',
  'p_not_there',
]

const escape = (id: string) => id.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
const EXACT_ID = new RegExp(`(?<![A-Za-z0-9_])(${[...WORLD_IDS, ...FIXTURE_IDS].map(escape).join('|')})(?![A-Za-z0-9_])`)

/**
 * Id shapes, whatever the id: settlement demand ids (`sd_…`), fee ids
 * (`fee_…`), and the `vendor_…` / `prod_…` / `pop_…` prefixes the shipped
 * worlds use. Field names of the API that share a prefix are the contract
 * itself, not world ids, and are listed here.
 */
const FIELD_NAMES = new Set([
  'vendor_id',
  'vendor_label',
  'vendor_agents',
  'pop_id',
  'pop_label',
  'pop_count',
  'fee_id',
  'fee_amount',
  'fee_accrual_event',
])
const ID_SHAPED = /(?<![A-Za-z0-9_])(?:sd|fee|vendor|prod|pop)_[a-z0-9_]+/g

/**
 * The container refs spec 60 §Container kinds names as contract tokens. They
 * are the contract itself, not ids of one world, and the client names them in
 * one file: the one that states the kind of a container row. Anywhere else a
 * view that switched on a container ref would be deciding by name what the
 * snapshot already says.
 */
const CONTAINER_REF_TOKENS = ['pop_cash', 'customer_funds_cash_container', 'custodian_cash_container']
const CONTAINER_KINDS_FILE = 'src/containers.ts'
const CONTAINER_REF = new RegExp(`(?<![A-Za-z0-9_])(${CONTAINER_REF_TOKENS.join('|')})(?![A-Za-z0-9_])`)
/** The product class the Custodian cash line of that table reads. A class
 *  name of the config contract (CLAUDE.md `E_INVALID_PRODUCT_CLASS`). */
const CUSTODIAN_CLASS_TOKEN = 'CustodianProduct'

/** The id-shaped tokens of one line that are neither field names of the API
 *  nor, in the container-kinds file, the container refs the spec names. */
function idShaped(line: string, path: string): string[] {
  return (line.match(ID_SHAPED) ?? []).filter(
    (token) => !FIELD_NAMES.has(token) && !(path === CONTAINER_KINDS_FILE && CONTAINER_REF_TOKENS.includes(token)),
  )
}

/** The default `mal_id` used as a value: compared, or the whole of a string. */
const MAL_AS_ID = /(?:[=!]==?\s*['"`]MAL['"`])|(?:['"`]MAL['"`]\s*[=!]==?)|(?:\b(?:value|id|mal_id|malId)\s*[:=]\s*['"`]MAL['"`])/

function clientSources(): [string, string][] {
  return Object.entries(sources).filter(([path]) => !isTestFile(path))
}

function findings(check: (line: string, path: string) => string | null, files: [string, string][] = clientSources()): string[] {
  const out: string[] = []
  for (const [path, text] of files) {
    text.split('\n').forEach((line, index) => {
      const hit = check(line, path)
      if (hit !== null) out.push(`${path}:${index + 1}: ${hit}`)
    })
  }
  return out
}

describe('criterion 16: no world id in client code', () => {
  it('scans the client sources', () => {
    const paths = clientSources().map(([path]) => path)
    // The scan sees the store, the shell, the components and the sections.
    expect(paths).toContain('src/session/session.ts')
    expect(paths).toContain('src/session/context.tsx')
    expect(paths).toContain('src/App.tsx')
    expect(paths).toContain('src/format.ts')
    expect(paths).toContain('src/scope.ts')
    // Handoff 94: the filter definitions, the filter bar and the in-app links
    // build every option and resolve every id from held rows and the snapshot.
    expect(paths).toContain('src/filters.ts')
    expect(paths).toContain('src/useScope.tsx')
    expect(paths).toContain('src/nav.ts')
    expect(paths).toContain('src/components/FilterBar.tsx')
    expect(paths).toContain('src/components/IdLink.tsx')
    expect(paths).toContain('src/components/DetailPane.tsx')
    expect(paths).toContain('src/components/LogSection.tsx')
    // Handoff 95: the neighborhood diagram builds every node, edge and stock
    // from the snapshot and from event payloads (ADR-0011 decision 10).
    expect(paths).toContain('src/flows.ts')
    expect(paths).toContain('src/sections/Flows.tsx')
    // Handoff 96: the kind of a container row and the Balances row a link
    // opens are read from the snapshot (spec 60 §Container kinds).
    expect(paths).toContain('src/containers.ts')
    expect(paths).toContain('src/sections/Accounts.tsx')
    expect(paths).toContain('src/sections/world/Agents.tsx')
    expect(paths).toContain('src/sections/world/Pops.tsx')
    // Handoff 103: the Focus control and `Open in Flows` take every node from
    // the snapshot; the canvas draws what the session and `flows.ts` give it.
    expect(paths).toContain('src/components/FocusPicker.tsx')
    expect(paths).toContain('src/components/FlowLink.tsx')
    expect(paths).toContain('src/types.ts')
    expect(paths).toContain('src/index.css')
    expect(paths).toContain('index.html')
    expect(paths.some((p) => p.startsWith('src/components/'))).toBe(true)
    expect(paths.some((p) => p.startsWith('src/sections/'))).toBe(true)
    expect(paths.some(isTestFile)).toBe(false)
    // The text of each file is what is on disk, the stylesheet included.
    for (const path of [
      'src/session/session.ts',
      'src/App.tsx',
      'src/index.css',
      'index.html',
      'src/filters.ts',
      'src/flows.ts',
      'src/sections/Flows.tsx',
      'src/containers.ts',
    ]) {
      expect(sources[path].trim().length).toBeGreaterThan(0)
    }
    expect(sources['src/session/session.ts']).toContain('export class Session')
    expect(sources['src/containers.ts']).toContain('export function describeContainer')
  })

  it('reads every source file by walking the tree: a file of the Flows view is scanned wherever it stands', () => {
    const paths = clientSources().map(([path]) => path)
    // Every text file under src/ that is no test file, and the page: nothing
    // is picked by name, so the canvas, the Focus control and the files under
    // src/sections/ are in the scan as soon as they exist.
    const onDisk = Object.keys(sources).filter((path) => !isTestFile(path))
    expect([...paths].sort()).toEqual([...onDisk].sort())
    const flowFiles = paths.filter((path) => /flow|focus/i.test(path))
    expect(flowFiles).toEqual(expect.arrayContaining(['src/flows.ts', 'src/sections/Flows.tsx', 'src/components/FlowLink.tsx', 'src/components/FocusPicker.tsx']))
    for (const path of flowFiles) expect(sources[path].trim().length, path).toBeGreaterThan(0)
    // A file in a folder of its own is found too: the walk goes into every folder.
    const nested = paths.filter((path) => path.split('/').length > 3)
    expect(nested.length).toBeGreaterThan(0)
    // Whatever its name, a file of the Flows view with an id in it is reported.
    for (const path of [...flowFiles, 'src/sections/flows/AnyNewFile.tsx', 'src/flowsAnything.ts']) {
      const line = "if (node.id === 'vendor_alpha' || node.id === 'p_card') return"
      expect(findings((text) => EXACT_ID.exec(text)?.[1] ?? null, [[path, line]])).toEqual([`${path}:1: vendor_alpha`])
      expect(findings((text, at) => idShaped(text, at).join(', ') || null, [[path, "focus === 'prod_any_card'"]])).toEqual([`${path}:1: prod_any_card`])
    }
  })

  it('the captured default world is test data: it is full of world ids and is not client code', () => {
    const world = 'src/test/default-world.json'
    expect(sources[world]).toBeDefined()
    expect(isTestFile(world)).toBe(true)
    expect(isTestFile('src/test/defaultWorld.ts')).toBe(true)
    expect(clientSources().map(([path]) => path)).not.toContain(world)
    // The scan does find the ids of the default world in it.
    const hits = findings((line) => EXACT_ID.exec(line)?.[1] ?? null, [[world, sources[world]]])
    expect(hits.length).toBeGreaterThan(0)
    expect(hits[0]).toMatch(/^src\/test\/default-world\.json:\d+: /)
    for (const id of ['vendor_alpha', 'prod_prepaid_alpha', 'pop_main']) expect(sources[world]).toContain(`"${id}"`)
    // No client file reads it: only tests do.
    const readers = clientSources().filter(([, text]) => text.includes('default-world') || text.includes('defaultWorld'))
    expect(readers.map(([path]) => path)).toEqual([])
  })

  it('the patterns find an id when there is one, and pass the field names of the API', () => {
    for (const bad of ["if (id === 'vendor_alpha') {", 'const x = "prod_prepaid_beta"', "pops['pop_main']", "'v_issuer'", 'p_card']) {
      expect(EXACT_ID.test(bad)).toBe(true)
    }
    for (const good of ['vendor_id', 'product_id', 'pop_id', 'vendor_label', 'p1x', 'xpop1', 'step1']) {
      expect(EXACT_ID.test(good)).toBe(false)
    }
    const shaped = (line: string) => (line.match(ID_SHAPED) ?? []).filter((token) => !FIELD_NAMES.has(token))
    expect(shaped("trigger === 'sd_load_pop_to_rail'")).toEqual(['sd_load_pop_to_rail'])
    expect(shaped('fee_scheme_access')).toEqual(['fee_scheme_access'])
    expect(shaped('vendor_x pop_y prod_z')).toEqual(['vendor_x', 'pop_y', 'prod_z'])
    expect(shaped('data.vendor_id data.pop_id data.fee_id data.fee_amount vendor_label pop_label pop_count')).toEqual([])
    expect(shaped('product_id onboarded_pop_count mal_id fixed_component')).toEqual([])
    expect(MAL_AS_ID.test("if (agent === 'MAL') return")).toBe(true)
    expect(MAL_AS_ID.test('{ value: "MAL", label }')).toBe(true)
    expect(MAL_AS_ID.test('label: `MAL · ${mal}`')).toBe(false)
    expect(MAL_AS_ID.test('<Block title="Market At Large (MAL)">')).toBe(false)
  })

  it('the scan reports the ids of a file that has them', () => {
    // The fixture file is the positive control: it is full of invented ids.
    const fixture: [string, string][] = [['src/test/harness.ts', sources['src/test/harness.ts']]]
    const hits = findings((line) => EXACT_ID.exec(line)?.[1] ?? null, fixture)
    expect(hits.length).toBeGreaterThan(10)
    expect(hits.some((hit) => hit.endsWith(': v_issuer'))).toBe(true)
    expect(hits.some((hit) => hit.endsWith(': pop_a'))).toBe(true)
    expect(hits[0]).toMatch(/^src\/test\/harness\.ts:\d+: /)
  })

  it('holds no id of a shipped world or of the test fixtures', () => {
    expect(findings((line) => EXACT_ID.exec(line)?.[1] ?? null)).toEqual([])
  })

  it('holds no settlement demand, fee, vendor, product or Pop id of any world', () => {
    expect(
      findings((line, path) => {
        const tokens = idShaped(line, path)
        return tokens.length ? tokens.join(', ') : null
      }),
    ).toEqual([])
  })

  describe('handoff 96: the contract tokens of the container kinds', () => {
    const exact = (line: string) => EXACT_ID.exec(line)?.[1] ?? null
    const shaped = (line: string, path: string) => {
      const tokens = idShaped(line, path)
      return tokens.length ? tokens.join(', ') : null
    }
    const scan = (path: string, text: string) => [...findings(exact, [[path, text]]), ...findings(shaped, [[path, text]])]

    it('the container-kinds file names its two tokens, and they are not taken for world ids', () => {
      const lines = sources[CONTAINER_KINDS_FILE].split('\n')
      const naming = lines.filter((line) => line.includes('customer_funds_cash_container') || line.includes(CUSTODIAN_CLASS_TOKEN))
      // Each token stands there as a value the code compares, not only in a comment.
      expect(naming.some((line) => /=\s*'customer_funds_cash_container'/.test(line))).toBe(true)
      expect(naming.some((line) => new RegExp(`=\\s*'${CUSTODIAN_CLASS_TOKEN}'`).test(line))).toBe(true)
      for (const line of naming) {
        expect(exact(line)).toBeNull()
        expect(shaped(line, CONTAINER_KINDS_FILE)).toBeNull()
      }
      // In any file: neither token has the shape of an id.
      for (const path of [CONTAINER_KINDS_FILE, 'src/sections/Accounts.tsx']) {
        expect(scan(path, "if (ref === 'customer_funds_cash_container' && cls === 'CustodianProduct') return")).toEqual([])
      }
    })

    it('a world id beside a token is still caught, in that file too', () => {
      expect(scan(CONTAINER_KINDS_FILE, "const REF = 'customer_funds_cash_container' // as on prod_proto_bank_deposits")).toEqual([
        `${CONTAINER_KINDS_FILE}:1: prod_proto_bank_deposits`,
        `${CONTAINER_KINDS_FILE}:1: prod_proto_bank_deposits`,
      ])
      expect(scan(CONTAINER_KINDS_FILE, "const CLASS = 'CustodianProduct'\nif (vendor === 'vendor_proto_bank') return")).toEqual([
        `${CONTAINER_KINDS_FILE}:2: vendor_proto_bank`,
        `${CONTAINER_KINDS_FILE}:2: vendor_proto_bank`,
      ])
      // An id the lists do not know is caught by its shape, and a fixture id by its name.
      expect(scan(CONTAINER_KINDS_FILE, "row.product_id === 'prod_other_bank'")).toEqual([`${CONTAINER_KINDS_FILE}:1: prod_other_bank`])
      expect(scan(CONTAINER_KINDS_FILE, "holder === 'pop_b' || product === 'p_bank'")).toEqual([
        `${CONTAINER_KINDS_FILE}:1: pop_b`,
        `${CONTAINER_KINDS_FILE}:1: pop_b`,
      ])
      expect(scan(CONTAINER_KINDS_FILE, "product === 'p_bank'")).toEqual([`${CONTAINER_KINDS_FILE}:1: p_bank`])
    })

    it('the Pop cash ref is a contract token in that file only, and only as the whole token', () => {
      expect(scan(CONTAINER_KINDS_FILE, "const POP_CASH_REF = 'pop_cash'")).toEqual([])
      expect(scan('src/sections/Accounts.tsx', "if (row.container_ref === 'pop_cash') return")).toEqual(['src/sections/Accounts.tsx:1: pop_cash'])
      expect(scan('src/flows.ts', '// the `pop_cash` row')).toEqual(['src/flows.ts:1: pop_cash'])
      expect(scan(CONTAINER_KINDS_FILE, "'pop_cash_main'")).toEqual([`${CONTAINER_KINDS_FILE}:1: pop_cash_main`])
      expect(scan(CONTAINER_KINDS_FILE, "'pop_cash', 'pop_main'")).toEqual([
        `${CONTAINER_KINDS_FILE}:1: pop_main`,
        `${CONTAINER_KINDS_FILE}:1: pop_main`,
      ])
    })

    it('no other client file names a container ref of that table', () => {
      const elsewhere = clientSources().filter(([path]) => path !== CONTAINER_KINDS_FILE)
      expect(elsewhere.length).toBeGreaterThan(10)
      expect(findings((line) => CONTAINER_REF.exec(line)?.[1] ?? null, elsewhere)).toEqual([])
      // The pattern finds a ref when there is one, and not a longer name.
      for (const token of CONTAINER_REF_TOKENS) expect(CONTAINER_REF.test(`row.container_ref === '${token}'`)).toBe(true)
      expect(CONTAINER_REF.test('customer_funds_cash_container_2')).toBe(false)
      expect(CONTAINER_REF.test('my_pop_cash')).toBe(false)
      expect(CONTAINER_REF.test('customer_funds_container')).toBe(false)
    })
  })

  it('never uses the default MAL id as a value', () => {
    expect(findings((line) => (MAL_AS_ID.test(line) ? line.trim() : null))).toEqual([])
  })
})
