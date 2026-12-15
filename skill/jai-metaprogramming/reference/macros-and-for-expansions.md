# Macros, for_expansion and `,,` in depth

Validated on Jai beta 0.3.003 (13 Dec 2026; first written for 0.2.032). Examples 20–22 and 24–28 in
`examples/jai/jai-metaprogramming/`. Lessons: how_to/730 (for_expansion), 225 (`,,`), 497 (#caller_code), 600
(#insert with Code), 050 (#this in a Profile-style macro). The scope machinery is described in the CHANGELOG notes
of 0.3.001 and 0.3.002 (`library_search sources=["jai-changelog"] query="scope_bind macro_constant"`).

## What a macro is

`name :: (params) -> results #expand { ... }` is a procedure whose body is pasted into every call site after
typechecking the call. It is always inlined, fully typechecked, and hygienic.

| Inside the macro (0.3.003) | Meaning | Before 0.3 (now error / warning) |
|---|---|---|
| `x := 1;` | private to this expansion (the caller cannot see `x`) | same |
| `cs := #scope_caller` (parameter default) | a `Scope` value for the call site | — |
| `cs.x += 1;` | uses the caller's `x` (without `cs.`: "Undeclared identifier 'x'."; missing in the caller: "'x' is not a member of (unnamed).") | `` `x += 1; `` warns |
| `defer,scope(cs) stmt;` | runs stmt when the caller's current block ends | `` `defer stmt; `` error |
| `return,invoker v;` | returns from the procedure that invoked the (outermost) macro; v must fit its return type ("Type mismatch. Type wanted: s64; type given: string.") | `` `return v; `` error |
| `push_context,defer_pop(cs) c;` | context c for the rest of the caller's scope (Remap_Context does this) | `` `push_context,defer_pop c; `` error |
| `return,macro_constant v;` | the result is a compile-time constant at the call site; must be the macro's only return ("This 'return' is marked ',macro_constant', but another return exists …") | — (0.3.002) |
| a Scope returned with `,macro_constant`, caller writes `using M();` | the caller sees the names bound into it | `` `x := 1; `` warns |
| `return v;` | the macro's own result value | same |
| `#insert code_param;` | pastes a Code argument | same |
| `#procedure_name()`, `#this` | the caller's procedure (the macro is expanded into it) | same |

- Scope directives (0.3.001): `#scope_current`, `#scope_caller`, `#scope_ident(x)` (where x is bound),
  `#scope_parent()` / `#scope_parent(s_or_code)`, `#scope_body(proc_or_code)`, `#scope_arguments(p)`,
  `#scope_returns(p)`, `#scope_constants(p)`; `#scope_make(parent)` creates an empty imperative scope;
  `#scope_bind(s)(a, b)` binds your locals into a scope **you made** (anything else is rejected). `null` converts to
  the null Scope, which is falsy; scopes compare with `==` and work in `#if`. Lookup through `s.name` searches s and
  then its parents.
- Errors show the expansion chain: "Info: While expanding macro 'bump' here..." points at the call.
- A backtick outside a macro: "This declaration is backticked, but is not inside a macro." (plus the deprecation
  warning in 0.3.003).
- Arguments are evaluated once, before the body, like a procedure call (a side-effecting argument used twice ran
  once). Code parameters are not evaluated; they are pasted where you `#insert` them, as often as you insert them.
- Constant arguments stay constant inside the macro: `#caller_code` and `$args: ..Code` parameters can be used in
  `#run` and `#insert` inside the body (22).
- `using M();` where the caller already has a name the scope exports: "Redeclaration of 'x'." (verified).
- `defer,scope(s)` sets a hidden flag when reached and fires only if it was set, so a `defer,scope` in a branch that
  did not run does nothing (verified; plain `defer` is unchanged).
- Passing Code: `timed(3, #code runs += 1);` or `#code { a(); b(); }`. A `;` before the closing parenthesis
  (`#code runs += 1;)`) is a parse error ("')' expected.").

## Patterns (all verified in 24)

```jai
scope_trace :: (name: string, cs := #scope_caller) #expand {   // enter/leave logging around the caller's block
    print("enter %\n", name);
    defer,scope(cs) print("leave %\n", name);
}
return_if :: (failed: bool, value: int) #expand { if failed  return,invoker value; }   // early exit helper
bump      :: (cs := #scope_caller) #expand { cs.counter += 1; }                  // touch a caller variable
make_limits :: () -> Scope #expand {                                              // export names: using make_limits();
    lo, hi := 1, 9;
    s :: #scope_make(#scope_parent());
    #scope_bind(s)(lo, hi);
    return,macro_constant s;
}
timed :: (n: int, body: Code) #expand { for 1..n #insert body; }                  // run caller code n times
```
- Profiling macro: combine `#procedure_name()` or `#this` (the caller) with `defer,scope(cs)` to time the rest of the
  caller (how_to/050 shows a nested-depth version with `#add_context`).
- Constant expansion: `unroll :: ($count: int, body: Code) #expand { #insert -> string {...} }` generates count copies
  of the body; the loop variable lives in a scope made with `#scope_make(#scope_parent(body))`, bound once, and each
  copy is `#insert,scope(visible) body` (20).
- Expression text plus value: `check :: (cond: bool, call := #caller_code) #expand` prints the source of the failing
  condition (22). `show :: ($args: ..Code) #expand` labels each value with its expression (22); Print_Vars'
  `print_vars(...)` is the bundled version.

## Scope of inserted Code (verified in a probe)

| Inside a macro | Names in the Code resolve in |
|---|---|
| `#insert c` (c passed by the caller) | the scope where the `#code` was written: the caller's locals are visible |
| `#insert,scope() c` | the insertion point in the macro: macro locals are visible, caller locals are not |
| `#insert,scope(other_code) c` | the scope that `other_code` was written in (0.1.036; still works in 0.3.003) |
| `#insert,scope(s) c` with `s: Scope` | that scope (0.3.001); for_expansions insert into `body_scope` this way |
| generated strings / `compiler_get_code(root)` without a scope | the insertion point |

`compiler_get_code(root, original)` keeps the original's scope, which is what you want when rewriting a caller's
Code (21).

## Macro or procedure?

Use a procedure unless you need one of: the caller's variables or scope (`#scope_caller`), `return,invoker` /
`defer,scope(cs)` in the caller, Code arguments, the caller's syntax (`#caller_code`), or constants of the caller
propagated into the body. Every call pastes the body (code size, compile time), debugging steps through pasted
code, and macros cannot be stored in variables.

## for_expansion

```jai
for_expansion :: (r: *Ring, body: Code, flags: For_Flags, iterators: Scope, body_scope: Scope) #expand {
    REVERSE    :: (flags & .REVERSE) != 0;
    BY_POINTER :: (flags & .POINTER) != 0;
    for <=REVERSE i: 0..r.count-1 {
        #if BY_POINTER  it := *r.items[(r.head + i) % r.N];
        else            it :=  r.items[(r.head + i) % r.N];
        it_index := i;
        #scope_bind(iterators)(it, it_index);
        #insert,scope(body_scope) body;
    }
}
```
- `for x: container` looks for a macro named `for_expansion` whose first parameter matches the container (by value
  or by pointer; the by-pointer form is found for values too). Without one: "Undeclared identifier
  'for_expansion'."
- Since 0.3.001 the compiler creates two scopes and passes them in: `iterators` (bind `it`, `it_index` and any extra
  names there) and `body_scope` (insert the body there; its parent chain sees the iterators and the user's code). The
  user's names in `for v, i: c` are mapped onto `it`/`it_index` afterwards. `it_index` can be any type (a struct of
  coordinates, for example). Forgetting the bind: "Undeclared identifier 'it'." (verified).
- The pre-0.3 form `(c, body: Code, flags: For_Flags)` that declares `` `it ``/`` `it_index `` (or loops with
  ``for `it, `it_index: inner``) still compiles in 0.3.003 with "Backticked declarations are deprecated" warnings,
  but old-style and new-style expansions don't nest (an old one looping over a converted bundled container such as a
  Hash_Table gets an undeclared identifier). Convert when you touch it; Hash_Table's own for_expansion is the bundled
  model (`modules/Hash_Table.jai`).
- Flags: `.REVERSE` from `for <`, `.POINTER` from `for *`. They are constants inside the expansion, so use `#if`
  and the constant loop forms `for <=cond` and `for *=cond` (with a comma between them when both are given).
  Reject what you do not support at compile time: `#assert !(flags & .REVERSE) "…";` (27; error text
  "Compile-time assertion failed" plus "While expanding macro 'for_expansion' here...").
- Named iterators: any macro with the same signature, used as `for :name c`, e.g. `for :evens ring` (26). There is
  no renaming convention for extra variables bound into `iterators` (the user must know their names).
- Loop control inside the user's body is rewritten with `#insert,scope(body_scope) (...) body;`:
  - `break = break outer_label` makes `break` leave your outer loop (needed for nested loops, 26 Grid);
  - `continue = { ...; continue; }` customizes continue;
  - `remove = { ... }` implements `remove it` (swap-remove in a probe; Hash_Table, Bucket_Array and Xar implement
    it; Bit_Array uses `remove = #assert(false)` to forbid it).
- Bundled examples worth reading: Hash_Table (`for value, key: table`, supports remove), Bucket_Array, Bit_Array,
  Xar, Soa (iterates a struct-of-arrays by value, and by pointer via a temporary copy).
- Debugging: by default the debugger does not step into expansions; compile with `-debug_for` (or
  `Build_Options.debug_for_expansions = true`).

## Context changes with `,,`

```jai
#add_context depth: int;                           // a new field on the implicit context
say("nested",, depth = 2);                         // only for this call (and what it calls)
s := join("a", "b", "c", separator = "-",, temp);  // a bare Allocator means `allocator =`
log("value %\n", 7,, logger = quiet_logger);       // logger: (message: string, data: *void, info: Log_Info)
```
- `,,` is sugar for copying the context, changing fields, and `push_context` around the call; after the call the old
  values are back (28). The explicit form is `ctx := context; ctx.depth = 2; push_context ctx { ... }`.
- Any context field works: the base fields (`allocator`, `logger`, `logger_data`, `log_level`, `temporary_storage`,
  `assertion_failed`, ...; see `Context_Base` in modules/Runtime_Support.jai), fields that modules add with
  `#add_context` (Basic adds `print_style`), and your own. The context has a fixed maximum size
  (`Build_Options.context_size_max`, default 4096 bytes; `-context_size`).
- With metaprogramming this is how generated or library code is configured without new parameters.
- Types: the full context type is `#Context` (0.1.096; it can grow during compilation as modules add fields), e.g.
  `ctx: #Context = context;` or a parameter `c: *#Context`; a parameter of type `Context_Base` accepts `context` and
  sees only the base fields. Bare `Context` is gone ("Undeclared identifier 'Context'.", since 0.2.002; 41). Old code
  also passed allocators as named arguments (`copy_string(s, allocator = a)`); since 0.1.080 it is
  `copy_string(s,, allocator = a)`.

## Old macro and iteration code

| Old | Current |
|---|---|
| `#run_and_insert`, `#body_text` | `#insert #run f()`, `#insert -> string { ... }` |
| for_expansion with 4 parameters (2020) | `(container, body: Code, flags: For_Flags) #expand` (0.0.040) |
| `(container, body, flags)` + `` `it := …; `it_index := …; #insert body; `` | add `iterators: Scope, body_scope: Scope`; `#scope_bind(iterators)(it, it_index); #insert,scope(body_scope) body;` (0.3.001; old form warns in 0.3.003) |
| `` `defer ``, `` `return ``, `` `push_context,defer_pop `` | `defer,scope(cs)`, `return,invoker`, `push_context,defer_pop(cs)` with `cs := #scope_caller` (errors since 0.3.003) |
| `` `x `` (caller variable), `` `x := `` (declare in caller) | `cs.x`; a Scope returned with `return,macro_constant` and `using M();` (warnings since 0.3.003) |
| `c: Context`, `push_context my_ctx { }` | `#Context`; `push_context { }` pushes a default context (0.2.001) |
| `f(x, allocator = a)` | `f(x,, allocator = a)` / `f(x,, a)` |
| `for < i: n..0` (downward range) | `for < i: 0..n` (since 0.1.094; the old form now runs ZERO times without a warning) |
