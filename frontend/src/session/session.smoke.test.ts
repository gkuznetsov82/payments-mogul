import { beforeEach, describe, expect, it } from 'vitest'
import { MockEventSource, connect, createServer, makeSnapshot, rec, settle } from '../test/harness'

describe('session smoke', () => {
  beforeEach(() => MockEventSource.reset())

  it('connects in order and joins the stream by seq', async () => {
    const server = createServer({
      snapshot: makeSnapshot({ last_event_seq: 3 }),
      records: [
        rec(1, 4, 'value_transfer_event', { transfer_id: 'x1', status: 'executed' }),
        rec(2, 5, 'posting_entry_event', { posting_id: 'p1' }),
        rec(3, 5, 'tick_committed', {}),
      ],
    })
    const { session, es } = await connect(server)
    expect(server.calls.slice(0, 2).map((c) => c.path)).toEqual(['/snapshot', '/history/events'])
    expect(session.getState().conn).toBe('live')
    expect(session.getState().logs.accounts).toHaveLength(1)
    es.emit({ event: 'posting_entry_event', data: { tick_id: 5, posting_id: 'p1' }, seq: 2 })
    es.emit({ event: 'posting_entry_event', data: { tick_id: 6, posting_id: 'p2' }, seq: 4 })
    await settle()
    expect(session.getState().logs.books.map((e) => e.seq)).toEqual([2, 4])
    session.stop()
  })
})
