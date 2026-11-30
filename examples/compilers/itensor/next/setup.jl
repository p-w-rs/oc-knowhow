# Run once per Julia depot, before Pkg.instantiate(): the rewrite (ITensorBase, TensorAlgebra, GradedArrays) is
# registered only in the ITensor registry. General is added explicitly because Pkg adds it by itself only into a
# depot that has no registry at all.
using Pkg
installed = [r.name for r in Pkg.Registry.reachable_registries()]
"General" in installed || Pkg.Registry.add("General")
"ITensorRegistry" in installed || Pkg.Registry.add(url = "https://github.com/ITensor/ITensorRegistry")
