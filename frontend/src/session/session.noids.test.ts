// Handoff 93 criterion 16, checked mechanically: no vendor, product, Pop,
// demand or fee id is written into the client (CLAUDE.md §No hardcoding of
// world behavior). Every id the client shows comes from the snapshot or from
// an event payload. Handoff 94 keeps the rule for filters and links (spec 60
// §Web client filters and World layout, Filter rules): the scan covers them.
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

/** The default `mal_id` used as a value: compared, or the whole of a string. */
const MAL_AS_ID = /(?:[=!]==?\s*['"`]MAL['"`])|(?:['"`]MAL['"`]\s*[=!]==?)|(?:\b(?:value|id|mal_id|malId)\s*[:=]\s*['"`]MAL['"`])/

function clientSources(): [string, string][] {
  return Object.entries(sources).filter(([path]) => !isTestFile(path))
}

function findings(check: (line: string) => string | null, files: [string, string][] = clientSources()): string[] {
  const out: string[] = []
  for (const [path, text] of files) {
    text.split('\n').forEach((line, index) => {
      const hit = check(line)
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
    ]) {
      expect(sources[path].trim().length).toBeGreaterThan(0)
    }
    expect(sources['src/session/session.ts']).toContain('export class Session')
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
      findings((line) => {
        const tokens = (line.match(ID_SHAPED) ?? []).filter((token) => !FIELD_NAMES.has(token))
        return tokens.length ? tokens.join(', ') : null
      }),
    ).toEqual([])
  })

  it('never uses the default MAL id as a value', () => {
    expect(findings((line) => (MAL_AS_ID.test(line) ? line.trim() : null))).toEqual([])
  })
})
