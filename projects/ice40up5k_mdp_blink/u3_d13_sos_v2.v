// Morse SOS blinker for Lattice iCE40UP5K-MDP-EVN Rev D — U3 driving D13 (RGB LED).
// Drives all 3 D13 channels (Red B5/RGB1, Green A5/RGB2, Blue C5/RGB0) = White SOS
// at 8 mA per channel (CURRENT_MODE=0b0 full current, 0b000011 = 2 * 4 mA).
// NOTE: Requires J26 pins 3-4 shorted to supply VCC3V3HP -> RGB_Anode (D13 pin 1).

module u3_d13_sos_v2 (
    input  wire clk_27m,
    output wire d13_b, // C5
    output wire d13_r, // B5
    output wire d13_g  // A5
);
    // 1 Morse unit = 0.15 s at 27.000 MHz -> 4,050,000 cycles (5.10 s per SOS loop).
    localparam [21:0] UNIT_CYCLES = 22'd4_050_000;

    reg [21:0] tick_cnt = 22'd0;
    reg [5:0]  step     = 6'd0;
    reg        led_on   = 1'b1;

    always @(posedge clk_27m) begin
        if (tick_cnt == UNIT_CYCLES - 22'd1) begin
            tick_cnt <= 22'd0;
            if (step == 6'd33)
                step <= 6'd0;
            else
                step <= step + 6'd1;
        end else begin
            tick_cnt <= tick_cnt + 22'd1;
        end

        // S (. . .)  gap  O (- - -)  gap  S (. . .)  word gap
        case (step)
            6'd0, 6'd2, 6'd4,
            6'd8, 6'd9, 6'd10,
            6'd12, 6'd13, 6'd14,
            6'd16, 6'd17, 6'd18,
            6'd22, 6'd24, 6'd26:
                led_on <= 1'b1;
            default:
                led_on <= 1'b0;
        endcase
    end

    // Use SB_RGBA_DRV directly (CURREN=1, RGBLEDEN=1, all 3 PWM = led_on)
    SB_RGBA_DRV #(
        .CURRENT_MODE("0b0"),       // Full-current mode (4 mA per bit)
        .RGB0_CURRENT("0b000011"),  // 8 mA
        .RGB1_CURRENT("0b000011"),  // 8 mA
        .RGB2_CURRENT("0b000011")   // 8 mA
    ) u_rgb_drv (
        .CURREN  (1'b1),
        .RGBLEDEN(1'b1),
        .RGB0PWM (led_on),
        .RGB1PWM (led_on),
        .RGB2PWM (led_on),
        .RGB0    (d13_b),
        .RGB1    (d13_r),
        .RGB2    (d13_g)
    );
endmodule
