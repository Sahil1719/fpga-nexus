// Minimal 1 Hz LED blink test for Lattice ECP5-5G Versa (LFE5UM5G-45F, CABGA381)
// Clock: 100 MHz LVDS oscillator on P3 (P4 complement).
// User LEDs D25..D18 on E16..F16 (LVCMOS25, active-low).
module top (
    input  wire       clk,
    output wire [7:0] led
);
    // 100_000_000 Hz / 2^26 ~ 1.49 Hz toggle (~0.75 Hz full blink cycle)
    reg [26:0] ctr = 27'd0;
    always @(posedge clk) begin
        ctr <= ctr + 27'd1;
    end

    // Active-low LEDs: blink LED0..LED3 visibly (chasing/counter pattern)
    assign led[0] = ~ctr[25];       // D25 (E16) ~1.5 Hz
    assign led[1] = ~ctr[26];       // D24 (D17) ~0.75 Hz
    assign led[2] = ~ctr[24];       // D22 (D18) ~3 Hz
    assign led[3] = ctr[25];        // D21 (E18) opposite of D25
    assign led[4] = 1'b1;           // off
    assign led[5] = 1'b1;           // off
    assign led[6] = 1'b1;           // off
    assign led[7] = 1'b1;           // off
endmodule
