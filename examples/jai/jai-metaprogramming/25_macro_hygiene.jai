// Macros are hygienic: a macro cannot see the caller's locals unless it goes through the caller's
// Scope, and the caller cannot see the macro's locals unless the macro exports a Scope (`using`).
// Fix (0.3.001+): `add_to_total :: (amount: int, cs := #scope_caller) #expand { cs.total += amount; }`
// (before 0.3 the fix was a backtick, "`total += amount;"; backticked identifiers warn since 0.3.003).
// EXPECT-COMPILE-ERROR: Undeclared identifier 'total'.
// EXPECT-COMPILE-ERROR: While expanding macro 'add_to_total' here...

#import "Basic";

add_to_total :: (amount: int) #expand {
    total += amount;
}

main :: () {
    total := 0;
    add_to_total(5);
    print("%\n", total);
}
