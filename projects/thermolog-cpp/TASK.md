# Thermolog 1.0
Build a useful offline GPU telemetry analyzer for our dual-card workstation. C++20, standard library only, CMake 3.20+, Ninja, Clang on Windows. Target thermolog.exe at build root. CTest offline. No external processes or downloads. Work on current stage only. Use main.cpp, csv.hpp/cpp, metrics.hpp/cpp as stages require.
CLI reads stdin. Exact stdout with LF after every line. Success code 0 empty stderr. Unknown command, invalid args or arity (even no args) code 2 stderr usage followed by LF. Validate args first. Invalid CSV code 2 stderr data followed by LF. Errors have no stdout.
--help prints exactly thermolog 1.0
Data commands accept an optional final --gpu 3090 or --gpu 5060 (default 3090, selector implemented at real stage).
One CSV header with unique names in any order, required columns 3090_core,3090_hot,3090_W (replace prefix for other GPU). Ignore extra columns including empty values. Support LF, CRLF, quoted fields with commas and doubled quotes, no multiline fields. Ignore blank lines. Strip optional UTF8 BOM. Require equal column count and finite nonnegative decimal values in required columns, hot >= core. Reject trailing numeric junk. Validate entire input before output. Empty dataset invalid except count. Delta = hot minus core on SAME row. Output fields separated by one space, indices and counts integers, all other numbers fixed one decimal dot. No labels.
count prints number of samples.
summary prints count, max core, max hot, max delta, mean watts in that order.
pctl P prints nearest rank delta sorted ascending at one-based ceil(P*N/100). P integer 1..100 digits only.
alerts T prints one line per contiguous run of hot >= T with first and last sample indices (1 based inclusive) and max hot in run. No matches means empty output. T integer 0..200 digits only.
compare reads two nonempty datasets separated by a line exactly --- with its own header after separator. Print second minus first for max hot, max delta and mean watts. No plus prefix.
Support 20000+ records. Write meaningful CTest checks with portable C++ test programs or direct executable invocations. No hardcoded answers. Keep design concise.
