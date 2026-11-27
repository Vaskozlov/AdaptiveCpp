declare double @__nv_sin(double)
define void @test_kernel(ptr %out, double %x) {
  %v = call double @__nv_sin(double %x)
  store double %v, ptr %out
  ret void
}
