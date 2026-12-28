// Lattice ECP5-5G Versa (LFE5UM5G-45F, CABGA381)
// 10 -> 0 countdown on the 14-segment alphanumeric display (active-low),
// followed by a fast repeated sequential chase in physical row order (led[0..7]):
// D25 -> D24 -> D22 -> D21 -> D26 -> D27 -> D28 -> D29.
//
// On a single-digit 14-segment display, "10" is shown as "1" (0.45 s, DP on)
// -> brief blank (0.10 s) -> "0" (0.45 s, DP on) -> brief blank (0.15 s),
// then 9, 8, 7, 6, 5, 4, 3, 2, 1 (each 0.85 s on + 0.15 s blank),
// then "0" stays displayed while all 8 LEDs (D21..D29) blink in sequence (~80 ms per LED) repeatedly.
module top (
    input  wire        clk,     // 100 MHz LVDS on P3 (P4 complement)
    output wire [7:0]  led,     // Active-low user LEDs
    output wire [13:0] disp,    // Active-low 14-segment display (a..p)
    output wire        dp       // Active-low decimal point (U1)
);
    // 100 MHz clock divider ticks
    localparam integer TICKS_PER_10MS = 1_000_000; // 100 Hz tick

    reg [19:0] prescaler = 20'd0;
    reg        tick_10ms = 1'b0;

    always @(posedge clk) begin
        if (prescaler == TICKS_PER_10MS - 1) begin
            prescaler <= 20'd0;
            tick_10ms <= 1'b1;
        end else begin
            prescaler <= prescaler + 20'd1;
            tick_10ms <= 1'b0;
        end
    end

    // Countdown FSM states:
    // 0: "1" (with DP) for "10" (450 ms)
    // 1: blank gap (100 ms)
    // 2: "0" (with DP) for "10" (450 ms)
    // 3: blank gap (150 ms)
    // 4..12: digits 9 down to 1 (each 850 ms on, then 150 ms blank via gap_phase)
    // 13: "0" held steadily + fast LED chase D25->D24->D22->D21->D26->D27->D28->D29 forever
    reg [3:0] step      = 4'd0;
    reg       gap_phase = 1'b0;
    reg [6:0] wait_10ms = 7'd0;
    reg [2:0] led_idx   = 3'd0; // 0..7 => physical order D25, D24, D22, D21, D26, D27, D28, D29
    reg [3:0] chase_cnt = 4'd0; // 8 ticks = 80 ms per LED

    always @(posedge clk) begin
        if (tick_10ms) begin
            if (step == 4'd0) begin
                if (wait_10ms == 7'd44) begin
                    wait_10ms <= 7'd0;
                    step      <= 4'd1;
                end else begin
                    wait_10ms <= wait_10ms + 7'd1;
                end
            end else if (step == 4'd1) begin
                if (wait_10ms == 7'd9) begin
                    wait_10ms <= 7'd0;
                    step      <= 4'd2;
                end else begin
                    wait_10ms <= wait_10ms + 7'd1;
                end
            end else if (step == 4'd2) begin
                if (wait_10ms == 7'd44) begin
                    wait_10ms <= 7'd0;
                    step      <= 4'd3;
                end else begin
                    wait_10ms <= wait_10ms + 7'd1;
                end
            end else if (step == 4'd3) begin
                if (wait_10ms == 7'd14) begin
                    wait_10ms <= 7'd0;
                    gap_phase <= 1'b0;
                    step      <= 4'd4; // start at "9"
                end else begin
                    wait_10ms <= wait_10ms + 7'd1;
                end
            end else if (step < 4'd13) begin
                if (!gap_phase) begin
                    if (wait_10ms == 7'd84) begin
                        wait_10ms <= 7'd0;
                        gap_phase <= 1'b1;
                    end else begin
                        wait_10ms <= wait_10ms + 7'd1;
                    end
                end else begin
                    if (wait_10ms == 7'd14) begin
                        wait_10ms <= 7'd0;
                        gap_phase <= 1'b0;
                        step      <= step + 4'd1;
                    end else begin
                        wait_10ms <= wait_10ms + 7'd1;
                    end
                end
            end else begin
                // Final state (step == 13): display "0" steadily and chase all 8 LEDs (D21..D29) fast
                if (chase_cnt == 4'd7) begin
                    chase_cnt <= 4'd0;
                    led_idx   <= led_idx + 3'd1; // wraps 7 -> 0 automatically
                end else begin
                    chase_cnt <= chase_cnt + 4'd1;
                end
            end
        end
    end

    // Active-high 14-segment font patterns (exact output from prjtrellis make_14seg.py)
    function [13:0] seg_for_digit(input [3:0] d);
        case (d)
            4'd0: seg_for_digit = 14'b00000000111111; // 0 (a,b,c,d,e,f)
            4'd1: seg_for_digit = 14'b00000100000110; // 1 (b,c,j)
            4'd2: seg_for_digit = 14'b10001000011011; // 2 (a,b,d,e,k,p)
            4'd3: seg_for_digit = 14'b00001000001111; // 3 (a,b,c,d,k)
            4'd4: seg_for_digit = 14'b10001000100110; // 4 (b,c,f,k,p)
            4'd5: seg_for_digit = 14'b10001000101101; // 5 (a,c,d,f,k,p)
            4'd6: seg_for_digit = 14'b10001000111101; // 6 (a,c,d,e,f,k,p)
            4'd7: seg_for_digit = 14'b01000100000001; // 7 (a,j,n)
            4'd8: seg_for_digit = 14'b10001000111111; // 8 (a,b,c,d,e,f,k,p)
            4'd9: seg_for_digit = 14'b10001000100111; // 9 (a,b,c,f,k,p)
            default: seg_for_digit = 14'b00000000000000;
        endcase
    endfunction

    reg [13:0] active_segs;
    reg        active_dp;

    always @(*) begin
        active_dp = 1'b0;
        case (step)
            4'd0: begin active_segs = seg_for_digit(4'd1); active_dp = 1'b1; end
            4'd1: begin active_segs = 14'd0;               active_dp = 1'b0; end
            4'd2: begin active_segs = seg_for_digit(4'd0); active_dp = 1'b1; end
            4'd3: begin active_segs = 14'd0;               active_dp = 1'b0; end
            4'd4: active_segs = gap_phase ? 14'd0 : seg_for_digit(4'd9);
            4'd5: active_segs = gap_phase ? 14'd0 : seg_for_digit(4'd8);
            4'd6: active_segs = gap_phase ? 14'd0 : seg_for_digit(4'd7);
            4'd7: active_segs = gap_phase ? 14'd0 : seg_for_digit(4'd6);
            4'd8: active_segs = gap_phase ? 14'd0 : seg_for_digit(4'd5);
            4'd9: active_segs = gap_phase ? 14'd0 : seg_for_digit(4'd4);
            4'd10: active_segs = gap_phase ? 14'd0 : seg_for_digit(4'd3);
            4'd11: active_segs = gap_phase ? 14'd0 : seg_for_digit(4'd2);
            4'd12: active_segs = gap_phase ? 14'd0 : seg_for_digit(4'd1);
            4'd13: active_segs = seg_for_digit(4'd0);
            default: active_segs = 14'd0;
        endcase
    end

    // Active-low outputs to 14-segment display and DP
    assign disp = ~active_segs;
    assign dp   = ~active_dp;

    // LED mapping (active-low), physical PCB row order left-to-right (led[0..7]):
    // D25 (E16) -> D24 (D17) -> D22 (D18) -> D21 (E18) -> D26 (F17) -> D27 (F18) -> D28 (E17) -> D29 (F16)
    wire chasing = (step == 4'd13);
    assign led[0] = ~(chasing && (led_idx == 3'd0)); // D25 (E16, Yellow)
    assign led[1] = ~(chasing && (led_idx == 3'd1)); // D24 (D17, Yellow)
    assign led[2] = ~(chasing && (led_idx == 3'd2)); // D22 (D18, Green)
    assign led[3] = ~(chasing && (led_idx == 3'd3)); // D21 (E18, Green)
    assign led[4] = ~(chasing && (led_idx == 3'd4)); // D26 (F17, Red)
    assign led[5] = ~(chasing && (led_idx == 3'd5)); // D27 (F18, Red)
    assign led[6] = ~(chasing && (led_idx == 3'd6)); // D28 (E17, Red)
    assign led[7] = ~(chasing && (led_idx == 3'd7)); // D29 (F16, Red)
endmodule
