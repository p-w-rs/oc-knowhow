// Macros: a procedure marked #expand is pasted into the caller (always inlined, type checked).
// Names inside are hygienic (private). Since beta 0.3.001 a macro reaches the caller through a Scope
// value instead of backticks:
//   cs := #scope_caller        default argument: the scope the macro was called from
//   cs.counter += 1            read or write a caller variable          (old: `counter += 1)
//   defer,scope(cs) stmt       run stmt when the CALLER's block ends    (old: `defer stmt, error in 0.3.003)
//   return,invoker v           return from the procedure that called the macro (old: `return v, error)
//   using Macro();             the macro returns a Scope with ,macro_constant; its names appear at the
//                              call site                                (old: `name := ..., warns in 0.3.003)
// Arguments are evaluated once, like a procedure call. Code arguments are pasted with #insert.
// EXPECT: enter block
// EXPECT:   work inside block, counter = 2
// EXPECT: leave block (counter was 2)
// EXPECT: parse_age("42") = 42
// EXPECT: parse_age("-1") = -1 (early return from inside the macro)
// EXPECT: side effect ran once; twice = 8
// EXPECT: timed() ran the body 3 times
// EXPECT: using make_limits(): lo = 1, hi = 9
// EXPECT: LIMIT is a constant: 64

#import "Basic";

bump :: (cs := #scope_caller) #expand { cs.counter += 1; }

scope_trace :: (name: string, cs := #scope_caller) #expand {
    print("enter %\n", name);
    defer,scope(cs) print("leave % (counter was %)\n", name, cs.counter);
}

// Leaves the CALLER with `value` when the check fails: error handling without a nested `if` chain.
return_if :: (failed: bool, value: int) #expand {
    if failed  return,invoker value;
}

parse_age :: (text: string) -> int {
    n, ok := string_to_int(text);
    return_if(!ok, -2);
    return_if(n < 0, -1);
    return n;
}

side_effect :: () -> int { print("side effect ran once; "); return 4; }
twice :: (x: int) -> int #expand { return x + x; }

timed :: (times: int, body: Code) #expand {
    for 1..times  #insert body;
}

// Exports names to the caller: make a fresh scope, bind our locals into it, hand it back as a constant.
make_limits :: () -> Scope #expand {
    lo, hi := 1, 9;
    exported :: #scope_make(#scope_parent());
    #scope_bind(exported)(lo, hi);
    return,macro_constant exported;
}

// ,macro_constant also turns a macro's result into a compile-time constant at the call site.
limit :: () -> int #expand { return,macro_constant 64; }

main :: () {
    counter := 0;
    {
        scope_trace("block");
        bump(); bump();
        print("  work inside block, counter = %\n", counter);
    }
    print("parse_age(\"42\") = %\n", parse_age("42"));
    print("parse_age(\"-1\") = % (early return from inside the macro)\n", parse_age("-1"));
    v := twice(side_effect());
    print("twice = %\n", v);
    runs := 0;
    timed(3, #code runs += 1);
    print("timed() ran the body % times\n", runs);
    {
        using make_limits();
        print("using make_limits(): lo = %, hi = %\n", lo, hi);
    }
    LIMIT :: limit();
    #assert LIMIT == 64;
    print("LIMIT is a constant: %\n", LIMIT);
}
