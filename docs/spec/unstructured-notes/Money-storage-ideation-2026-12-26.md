# Money Storage Ideation 2026-12-26

Current design of the world (at least on the configuration level) is too simplistic. Money moves between agents, which is not how money actually works for the most part. Unless we are moving self-custodied crypto, or physical cash, there are intermediaries involved. Always. Even if we assume the Issuer is a bank, they would keep actual funds at the correspondent account: either at the central bank, or another commercial bank. Only from there they can be moved to other institutions. Physical cash locked in your own vault doesn't move anywhere without being physically taken out and driven to another location.

To make them more realistic, we should start differentiating between the asset containers types. 

## E-Money

If they keep electronic money of some sort (bank deposit, trust account, e-money, stored value, etc) then they are deposited in an underlying institution that would actually keep cash. Now, of course, we aren't gonna simulate the total depth of it and nesting - commercial banks keep corresponding accounts with one another, and central banks, so it's hard to track where the actual cash is. We follow the just-enough modeling paradigm, and the whole reason we do this, is to include the existence of intermediaries. They introduce their own friction (i.e. they can be down when you need them), schedules (banks are not open 24x7), fees, and credit risks (can go bust and you lose what you kept there) - which are all relevant for our modeling purposes. They may have their own intermediaries, but we don't need to model their unlimited depth, unless there is a particular scenario where we want that nesting to be visible, e.g. a super-provider who powers a bunch of fintechs, who in turn serve others. Hence if there is money in the bank, then provider can instruct the bank to do the settlement, or see the balances there, but it doesn't actually have the money in hand. 

This is also a concept that will deal with pops own funds in a more comprehensive way. Pops can have "own funds" sitting as bank balances at either individually modeled banks setup through world generation, or at a single Proto-Bank that holds balances MAL-style and accepts as correspondent for funding rails, to make them more realistic. Pops will then direct Load to their Bank/Proto-Bank who will in turn trigger transfer to Provider. 

Will be denominated in fiat currency.

## Cash

Agents can keep cash-in-hand. Easiest is pops - their "own funds" start as cash that they have in their socks. Cash-in-hand can be deposited somewhere, or stored for free. It is a simplification, but we can live with it for now.

Will be denominated in fiat currency.

## Digital Assets

Can be self-custodied by the agent, and then not relying on anyone else to move or store. Can be moved without restriction at any point in time to any counterparty that can receive digital assets.

Can be custodied by another agent, and then effectively follows the "bank" concept from E-Money, but for DA. They can similarly be nested, but that doesn't have to be modeled every time.

Will be denominated in digital asset type.

## Equities

At later stages we should also be able to handle securities issued by third parties. 