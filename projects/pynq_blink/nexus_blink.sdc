# PYNQ-Z2 PL clock: 125 MHz
# Clock period: 8 ns
create_clock -name sys_clk -period 8.000 [get_ports {clk_125mhz}]
