# Ideation Note 2026-12-25

**Status:** Promoted into ADR-0005 Stage 5 on 2026-12-26, at the owner's request. The numbered specs and handoff `81` are authoritative. This note remains ideation. Owner correction the same day: denied onboarding is not offboarding. Rejected applicants return to those who have not applied and may apply again.

Pops segments begin as starting user distribution, that determines their base behavior. Eventually it will cover selection of their preferences, etc, but now we would focus on their spend patterns and further splicing of pops.

## **Spend Behaviors**

Behavior settings. In this ideation we will consider the spending parts. Pops have spending needs that are described as types of merchants they would spend in, how much per period, and at what average ticket. Something like:
[monthly-spend]
    [domestic]
        [grocery]
            [in-person]
                share-of-wallet: 25%
                avg-ticket: 150$
        [travel]
            [e-com]
                share-of-wallet: 10%
                avg-ticket: 15$
        [fnb]
            [in-person]
                share-of-wallet: 30%
                avg-ticket: 25$
        [gambling]
            [e-com]
                share-of-wallet: 10%
                avg-ticket: 50$
        [atm]
            [in-person]
                share-of-wallet: 10%
                avg-ticket: 50$
    [overseas]
        [fnb]
            [in-person]
                share-of-wallet: 5%
                avg-ticket: 40$
        [travel]
            [e-com]
                share-of-wallet: 5%
                avg-ticket 250$
Pops do not know anything about tokenization, 3DS, MCCs, etc. All of this only appears depending on which merchant they hit and with what instrument. Note that in-person can be QR or card, so that choice is not fixed to the instrument. This is what people really need to pay for.

Therefore when pops generate Spend, it will be assembled in accordance with their spending needs above, and be passed to the merchant agent - at the moment the RoTW sink ones.

The merchant agent in turn, depending on the payment instrument that pops used to initiate Spend will generate the transaction to the upstream provider. In particular for cards they will have the coding tables that will determine how pop Spend is converted into a payment scheme transaction:

[default] ** catch-all provision if there is a new Spend category fed by a pop that merchant agent doesn't know how to handle
    MCC: 7299
    3DS: 100%
[grocery]
    MCC: 5411
    3DS: 50%
[fnb]
    MCC: 5812
    3DS: 50%

List of parameters will grow and be applicable depending on the transaction context, to be fed further upstream. These parameters are especially important in determination of IRF and scheme fees to reflect realistic split. In further scenario play, acquirers may engage in miscoding practices for example, by shifting MCC to get favorable interchange or better acceptance rates at the cost of compliance risks.

As intents travel through the gates of merchants -> acquirers, they get enriched by these additional data elements (eg spend type, then MCCs, etc), that will eventually reach payment scheme, processor and issuer - all available for calculation of applicable fees and implementation of variable friction levels for example.

## Pop in-game evolution

Pops begin as a monolithic segment with no further distinction, but further splinters based on in-game events. The actual splinters will be implemented as logic of pops agent, and include the following product-specific categories:

1. Active - those who duly execute share-of-wallet settings as per section above. 

2. Dormant - pops that no longer transact as they became unspecifically disinterested in the product, following attrition settings. They can be resurrected back to Active at later stages when Dormant will have sub-status of why they became disinterested, e.g. perceived vs actual cost disillusion, better competitive product onboarded and consumed share-of-wallet. This is the equivalent of "Offboaded", but due to pop initiative rather than provider.

3. Offboarded - those that have been denied by the provider and therefore also not transacting. In the current stage they are terminally offboarded and can not reapply. In subsequent releases sub-status to be introduced that will determine further eligibility to onboard, if provider's policy changes. 

   
