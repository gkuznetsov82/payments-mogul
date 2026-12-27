"""Role resolution per spec 40 §pipeline_role_bindings and §Context role
references (ADR-0005), plus path-pattern expansion.

The same pipeline profile is reused across products; the per-product
`pipeline_role_bindings` map symbolic role names to concrete refs. A path
pattern like `[Managed-Funds][{product_role}][Settlement][{counterparty_role}]`
is expanded by substituting placeholders with the resolved ID strings.

Context references (spec 33 §Context-resolved role references) resolve from
the intent being processed instead of from the bindings:

    ctx.instrument          the instrument product and its owning vendor
    ctx.instrument.<role>   <role> as bound in the instrument product's entity_roles
    ctx.upstream            the product that handed the intent to this product
    ctx.origin              the product that received the root from the Pop
    ctx.pop                 the Pop of the intent, as a settlement party
                            (ADR-0005 decision 37); `{ctx.pop}` in a path is
                            the Pop's id

A resolver is built per (product, intent) so the existing `resolve` /
`expand_path` call sites need no extra argument.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Optional

from engine.config.models import (
    CONTEXT_REF_PREFIX,
    CTX_POP_OWN_FUNDS,
    CTX_POP_PLACEHOLDER,
    PipelineRoleBindings,
    PipelineRoleSelector,
)
from engine.pipeline.intents import IntentContext


# Placeholders may be bound role names or dotted context references.
_PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*(?:\.[a-zA-Z_][a-zA-Z0-9_]*)*)\}")
_ROLE_NAME_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")

CTX_INSTRUMENT = "ctx.instrument"
CTX_UPSTREAM = "ctx.upstream"
CTX_ORIGIN = "ctx.origin"
# Spec 33 §Stage 3: `{ctx.pop}` is a path placeholder (the Pop of the intent).
# Spec 33 §Stage 5: `ctx.pop` is also a settlement role, creditor or debtor of
# a settlement demand. `ctx.pop.own_funds` is retired (spec 50 §Stage 5
# `E_POP_FUNDS_REF_INVALID`) and is no longer a context reference.
CTX_POP = CTX_POP_PLACEHOLDER
CTX_POP_FUNDS = CTX_POP_OWN_FUNDS

# Resolves (vendor_id, product_id) of a product to its role bindings. Used for
# `ctx.instrument.<role>`, which reads the instrument product's bindings.
BindingsLookup = Callable[[str, str], Optional[PipelineRoleBindings]]


class RoleResolutionError(Exception):
    pass


class ContextResolutionError(RoleResolutionError):
    """A context reference could not be resolved for this intent."""


def is_context_ref(ref: str) -> bool:
    return isinstance(ref, str) and ref.startswith(CONTEXT_REF_PREFIX)


def context_ref_error(ref: str) -> Optional[str]:
    """Spec 50 §E_PIPELINE_CONTEXT_REF_INVALID: return a message when `ref`
    begins with `ctx.` but is not an allowed context reference, else None."""
    if not is_context_ref(ref):
        return None
    if ref in (CTX_INSTRUMENT, CTX_UPSTREAM, CTX_ORIGIN, CTX_POP):
        return None
    if ref == CTX_POP_FUNDS:
        return (f"'{ref}' is retired (ADR-0005 Stage 5): the Pop is a settlement party "
                f"named '{CTX_POP}'")
    prefix = CTX_INSTRUMENT + "."
    if ref.startswith(prefix):
        role = ref[len(prefix):]
        if _ROLE_NAME_RE.match(role):
            return None
        return f"'{ref}' is not a valid ctx.instrument.<role> reference"
    return (f"'{ref}' is not one of ctx.instrument, ctx.instrument.<role>, "
            f"ctx.upstream, ctx.origin, ctx.pop")


def instrument_role_of(ref: str) -> Optional[str]:
    """Return `<role>` for a `ctx.instrument.<role>` reference, else None."""
    prefix = CTX_INSTRUMENT + "."
    if ref.startswith(prefix):
        return ref[len(prefix):]
    return None


def placeholders_in(pattern: str) -> list[str]:
    """All `{...}` placeholders of a path pattern, bound or context."""
    return _PLACEHOLDER_RE.findall(pattern)


@dataclass(frozen=True)
class ResolvedRole:
    role: str
    agent_id: Optional[str] = None
    product_id: Optional[str] = None
    local: bool = False

    def as_id_string(self) -> str:
        if self.product_id:
            return self.product_id
        if self.agent_id:
            return self.agent_id
        if self.local:
            return "local"
        return self.role


class RoleResolver:
    def __init__(self,
                 bindings: Optional[PipelineRoleBindings],
                 ctx: Optional[IntentContext] = None,
                 bindings_lookup: Optional[BindingsLookup] = None) -> None:
        self.bindings = bindings or PipelineRoleBindings()
        self.ctx = ctx
        self._bindings_lookup = bindings_lookup

    # ------------------------------------------------------------------ public API

    def resolve(self, role: str) -> ResolvedRole:
        if is_context_ref(role):
            return self._resolve_context(role)
        sel = self.bindings.entity_roles.get(role)
        if sel is None:
            raise RoleResolutionError(
                f"role {role!r} not bound in pipeline_role_bindings.entity_roles"
            )
        return _selector_to_resolved(role, sel)

    def expand_path(self, pattern: str) -> str:
        """Substitute {role} / {ctx.*} placeholders with resolved ID strings."""
        def repl(match: re.Match) -> str:
            placeholder = match.group(1)
            if placeholder == CTX_POP:
                if self.ctx is None:
                    raise ContextResolutionError(
                        "path placeholder '{ctx.pop}' used where no intent context is available"
                    )
                return self.ctx.pop_id
            if is_context_ref(placeholder):
                return self._resolve_context(placeholder).as_id_string()
            sel = self.bindings.entity_roles.get(placeholder)
            if sel is None:
                # Try default product role for `product_role`-style placeholders.
                if placeholder == "product_role" and self.bindings.default_product_role:
                    sel = self.bindings.entity_roles.get(self.bindings.default_product_role)
            if sel is None:
                raise RoleResolutionError(
                    f"path placeholder '{{{placeholder}}}' not bound"
                )
            return _selector_to_id(sel)
        return _PLACEHOLDER_RE.sub(repl, pattern)

    # ------------------------------------------------------------------ context refs

    def _resolve_context(self, ref: str) -> ResolvedRole:
        err = context_ref_error(ref)
        if err is not None:
            raise ContextResolutionError(err)
        ctx = self.ctx
        if ctx is None:
            raise ContextResolutionError(
                f"context reference {ref!r} used where no intent context is available"
            )
        if ref == CTX_POP:
            # Spec 33 §Stage 5: the Pop as a settlement party. It owns no
            # product; payments reach its built-in own-funds container.
            return ResolvedRole(role=ref, agent_id=ctx.pop_id, product_id=None)
        if ref == CTX_INSTRUMENT:
            return ResolvedRole(role=ref, agent_id=ctx.instrument_vendor_id,
                                product_id=ctx.instrument_product_id)
        if ref == CTX_ORIGIN:
            return ResolvedRole(role=ref, agent_id=ctx.origin_vendor_id,
                                product_id=ctx.origin_product_id)
        if ref == CTX_UPSTREAM:
            if ctx.upstream is None:
                raise ContextResolutionError(
                    "ctx.upstream is absent on the root intent at the origin product"
                )
            return ResolvedRole(role=ref, agent_id=ctx.upstream_vendor_id,
                                product_id=ctx.upstream_product_id)
        role = instrument_role_of(ref)
        if role is None:
            raise ContextResolutionError(f"unsupported context reference {ref!r}")
        if self._bindings_lookup is None:
            raise ContextResolutionError(
                f"{ref!r} needs the instrument product's bindings but no lookup is configured"
            )
        inst_bindings = self._bindings_lookup(ctx.instrument_vendor_id, ctx.instrument_product_id)
        sel = inst_bindings.entity_roles.get(role) if inst_bindings is not None else None
        if sel is None:
            raise ContextResolutionError(
                f"instrument product ({ctx.instrument_vendor_id}, {ctx.instrument_product_id}) "
                f"does not bind role {role!r} referenced as {ref!r}"
            )
        return _selector_to_resolved(ref, sel)


def _selector_to_resolved(role: str, sel: PipelineRoleSelector) -> ResolvedRole:
    return ResolvedRole(
        role=role,
        agent_id=sel.agent_id,
        product_id=sel.product_id,
        local=bool(sel.local),
    )


def _selector_to_id(sel: PipelineRoleSelector) -> str:
    if sel.product_id:
        return sel.product_id
    if sel.agent_id:
        return sel.agent_id
    if sel.local:
        return "local"
    raise RoleResolutionError("selector has no concrete target")
