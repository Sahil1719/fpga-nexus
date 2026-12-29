// Minimal volatile CRAM smoke test for Lattice iCE40UP5K-MDP-EVN Rev D (U3).
// Clock: U14 27.000 MHz oscillator via J23 (pins 2-3) -> OSC_CLK -> U3 ball B3.
// LEDs (active-low to VCC3V3 via 470 ohm, Sheet 13):
//   D7 (Red, LED1)   -> R124 (0 ohm) -> SPARE_C1 -> U3 ball B1 (IOB_10A)
//   D2 (Green, LED2) -> R128 (0 ohm) -> SPARE_C2 -> U3 ball F2 (IOB_24A)
// Driven open-drain (0 = ON, Z = OFF) so 3.3 V LED anodes never back-power VCCIO.

module u3_led_blink (
    input  wire clk_27m,
    output wire d7_red_n,
    output wire d2_green_n
);
    // 27,000,000 Hz / 13,500,000 = 2 toggles/sec (1 Hz full alternating cycle)
    localparam integer HALF_PERIOD = 13_500_000;

    reg [23:0] counter = 24'd0;
    reg        phase   = 1'b0;

    always @(posedge clk_27m) begin
        if (counter == HALF_PERIOD - 1) begin
            counter <= 24'd0;
            phase   <= ~phase;
        end else begin
            counter <= counter + 24'd1;
        end
    end

    // Active-low open-drain drive: alternating Red (D7) and Green (D2) at 1 Hz
    assign d7_red_n   = (phase == 1'b0) ? 1'b0 : 1'bz;
    assign d2_green_n = (phase == 1'b1) ? 1'b0 : 1'bz;
endmodule
