// Experimental open-source MIPI DSI LPDT "HELLO WORLD" display driver
// Target: Lattice iCE40UP5K-MDP-EVN Rev D — U1 (Display FPGA, iCE40UP5K-UWG30)
// Panel : LH154Q01 (240x240, 1-lane MIPI DSI, Command Mode, RGB888 0x77)
// Clock : U14 27.000 MHz oscillator via J23 (2-3) -> OSC_CLK_A -> U1 ball B3
// Note  : Pure Low-Power Data Transmission (LPDT, escape 0x87, ~3.375 Mbps).
//         HS pins (C3, F4, B1, F2) stay tri-stated so 1k resistors do not fight LP 30R lines.

module u1_dsi_hello (
    input  wire clk_27m,
    output wire dsi_lp_clkp, // E4 -> R46 (30R) -> DSI_CLKP
    output wire dsi_lp_clkn, // D5 -> R72 (30R) -> DSI_CLKN
    output reg  dsi_lp_d0p,  // F5 -> R36 (30R) -> DSI_D0P
    output reg  dsi_lp_d0n,  // E5 -> R33 (30R) -> DSI_D0N
    output wire dsi_hs_clkp, // C3 -> R71 (1k)  -> DSI_CLKP (Hi-Z)
    output wire dsi_hs_clkn, // F4 -> R38 (1k)  -> DSI_CLKN (Hi-Z)
    output wire dsi_hs_d0p,  // B1 -> R39 (1k)  -> DSI_D0P  (Hi-Z)
    output wire dsi_hs_d0n   // F2 -> R34 (1k)  -> DSI_D0N  (Hi-Z)
);
    // Keep Clock Lane in LP-11 stop state (LPDT is self-clocked on Data Lane 0).
    assign dsi_lp_clkp = 1'b1;
    assign dsi_lp_clkn = 1'b1;

    // Keep HS pins tri-stated while operating in LP mode.
    assign dsi_hs_clkp = 1'bz;
    assign dsi_hs_clkn = 1'bz;
    assign dsi_hs_d0p  = 1'bz;
    assign dsi_hs_d0n  = 1'bz;

    // T_lpx = 4 clocks @ 27 MHz = 148.1 ns (3.375 Mbps LPDT, safely >= 50 ns D-PHY min)
    localparam [1:0] LPX_LAST = 2'd3;

    // 5x7 font glyph row lookup (bit 4 = leftmost pixel, bit 0 = rightmost pixel).
    // Characters: 0=H, 1=E, 2=L, 3=O, 4=W, 5=R, 6=D
    function [4:0] glyph_row;
        input [2:0] ch;
        input [2:0] row;
        begin
            glyph_row = 5'b00000;
            case ({ch, row})
                // H (0)
                {3'd0, 3'd0}: glyph_row = 5'b10001;
                {3'd0, 3'd1}: glyph_row = 5'b10001;
                {3'd0, 3'd2}: glyph_row = 5'b10001;
                {3'd0, 3'd3}: glyph_row = 5'b11111;
                {3'd0, 3'd4}: glyph_row = 5'b10001;
                {3'd0, 3'd5}: glyph_row = 5'b10001;
                {3'd0, 3'd6}: glyph_row = 5'b10001;
                // E (1)
                {3'd1, 3'd0}: glyph_row = 5'b11111;
                {3'd1, 3'd1}: glyph_row = 5'b10000;
                {3'd1, 3'd2}: glyph_row = 5'b10000;
                {3'd1, 3'd3}: glyph_row = 5'b11110;
                {3'd1, 3'd4}: glyph_row = 5'b10000;
                {3'd1, 3'd5}: glyph_row = 5'b10000;
                {3'd1, 3'd6}: glyph_row = 5'b11111;
                // L (2)
                {3'd2, 3'd0}: glyph_row = 5'b10000;
                {3'd2, 3'd1}: glyph_row = 5'b10000;
                {3'd2, 3'd2}: glyph_row = 5'b10000;
                {3'd2, 3'd3}: glyph_row = 5'b10000;
                {3'd2, 3'd4}: glyph_row = 5'b10000;
                {3'd2, 3'd5}: glyph_row = 5'b10000;
                {3'd2, 3'd6}: glyph_row = 5'b11111;
                // O (3)
                {3'd3, 3'd0}: glyph_row = 5'b01110;
                {3'd3, 3'd1}: glyph_row = 5'b10001;
                {3'd3, 3'd2}: glyph_row = 5'b10001;
                {3'd3, 3'd3}: glyph_row = 5'b10001;
                {3'd3, 3'd4}: glyph_row = 5'b10001;
                {3'd3, 3'd5}: glyph_row = 5'b10001;
                {3'd3, 3'd6}: glyph_row = 5'b01110;
                // W (4)
                {3'd4, 3'd0}: glyph_row = 5'b10001;
                {3'd4, 3'd1}: glyph_row = 5'b10001;
                {3'd4, 3'd2}: glyph_row = 5'b10001;
                {3'd4, 3'd3}: glyph_row = 5'b10101;
                {3'd4, 3'd4}: glyph_row = 5'b10101;
                {3'd4, 3'd5}: glyph_row = 5'b11011;
                {3'd4, 3'd6}: glyph_row = 5'b10001;
                // R (5)
                {3'd5, 3'd0}: glyph_row = 5'b11110;
                {3'd5, 3'd1}: glyph_row = 5'b10001;
                {3'd5, 3'd2}: glyph_row = 5'b10001;
                {3'd5, 3'd3}: glyph_row = 5'b11110;
                {3'd5, 3'd4}: glyph_row = 5'b10100;
                {3'd5, 3'd5}: glyph_row = 5'b10010;
                {3'd5, 3'd6}: glyph_row = 5'b10001;
                // D (6)
                {3'd6, 3'd0}: glyph_row = 5'b11110;
                {3'd6, 3'd1}: glyph_row = 5'b10001;
                {3'd6, 3'd2}: glyph_row = 5'b10001;
                {3'd6, 3'd3}: glyph_row = 5'b10001;
                {3'd6, 3'd4}: glyph_row = 5'b10001;
                {3'd6, 3'd5}: glyph_row = 5'b10001;
                {3'd6, 3'd6}: glyph_row = 5'b11110;
                default:      glyph_row = 5'b00000;
            endcase
        end
    endfunction

    // Map pixel (x, y) in [0..239]x[0..239] -> 24-bit RGB
    // Scale 6x (30x42 px per char, 6 px gap -> stride 36, 5 chars = 174 px, x0 = 33).
    // Row 1 "HELLO": y = 58..99   Row 2 "WORLD": y = 124..165   Accent bar: y = 186..191
    function [23:0] pixel_rgb;
        input [7:0] x;
        input [7:0] y;
        reg        in_row1, in_row2;
        reg [7:0]  ly, lx;
        reg [2:0]  gy, gx, ci;
        reg        g_valid;
        reg [2:0]  ch;
        reg [4:0]  bits;
        begin
            // Defaults
            in_row1 = (y >= 8'd58)  && (y < 8'd100);
            in_row2 = (y >= 8'd124) && (y < 8'd166);
            ly      = in_row1 ? (y - 8'd58) : (y - 8'd124);
            if      (ly < 8'd6)  gy = 3'd0;
            else if (ly < 8'd12) gy = 3'd1;
            else if (ly < 8'd18) gy = 3'd2;
            else if (ly < 8'd24) gy = 3'd3;
            else if (ly < 8'd30) gy = 3'd4;
            else if (ly < 8'd36) gy = 3'd5;
            else                 gy = 3'd6;

            g_valid = 1'b0;
            ci = 3'd0;
            lx = 8'd0;
            if (x >= 8'd33 && x < 8'd63)       begin ci = 3'd0; lx = x - 8'd33;  g_valid = 1'b1; end
            else if (x >= 8'd69 && x < 8'd99)  begin ci = 3'd1; lx = x - 8'd69;  g_valid = 1'b1; end
            else if (x >= 8'd105 && x < 8'd135)begin ci = 3'd2; lx = x - 8'd105; g_valid = 1'b1; end
            else if (x >= 8'd141 && x < 8'd171)begin ci = 3'd3; lx = x - 8'd141; g_valid = 1'b1; end
            else if (x >= 8'd177 && x < 8'd207)begin ci = 3'd4; lx = x - 8'd177; g_valid = 1'b1; end

            if      (lx < 8'd6)  gx = 3'd0;
            else if (lx < 8'd12) gx = 3'd1;
            else if (lx < 8'd18) gx = 3'd2;
            else if (lx < 8'd24) gx = 3'd3;
            else                 gx = 3'd4;

            ch = 3'd0;
            if (in_row1) begin
                case (ci)
                    3'd0: ch = 3'd0; // H
                    3'd1: ch = 3'd1; // E
                    3'd2: ch = 3'd2; // L
                    3'd3: ch = 3'd2; // L
                    3'd4: ch = 3'd3; // O
                    default: ch = 3'd0;
                endcase
            end else begin
                case (ci)
                    3'd0: ch = 3'd4; // W
                    3'd1: ch = 3'd3; // O
                    3'd2: ch = 3'd5; // R
                    3'd3: ch = 3'd2; // L
                    3'd4: ch = 3'd6; // D
                    default: ch = 3'd0;
                endcase
            end

            bits = glyph_row(ch, gy);

            if (x < 8'd5 || x >= 8'd235 || y < 8'd5 || y >= 8'd235)
                pixel_rgb = 24'h38BDF8; // cyan border
            else if (in_row1 && g_valid && bits[3'd4 - gx])
                pixel_rgb = 24'hFFFFFF; // white HELLO
            else if (in_row2 && g_valid && bits[3'd4 - gx])
                pixel_rgb = 24'h7DD3FC; // sky cyan WORLD
            else if (y >= 8'd186 && y < 8'd192 && x >= 8'd33 && x < 8'd207)
                pixel_rgb = 24'hFB923C; // orange accent bar
            else
                pixel_rgb = 24'h0B1730; // deep navy background
        end
    endfunction

    // Init command packets ROM (verified ECC & CRC-16)
    // cmd_idx:
    //   0: SWRESET  [05 01 00 10]                                    wait 150 ms
    //   1: SLPOUT   [05 11 00 36]                                    wait 150 ms
    //   2: COLMOD   [15 3A 77 1F]                                    wait  10 ms
    //   3: MADCTL   [15 36 00 29]                                    wait  10 ms
    //   4: CASET    [39 05 00 36  2A 00 00 00 EF  48 03]             wait  10 ms
    //   5: RASET    [39 05 00 36  2B 00 00 00 EF  0C 08]             wait  10 ms
    //   6: NORON    [05 13 00 2A]                                    wait  20 ms
    //   7: DISPON   [05 29 00 1C]                                    wait  50 ms
    function [3:0] cmd_len;
        input [2:0] idx;
        begin
            case (idx)
                3'd4, 3'd5: cmd_len = 4'd11;
                default:    cmd_len = 4'd4;
            endcase
        end
    endfunction

    function [23:0] cmd_delay_cycles;
        input [2:0] idx;
        begin
            case (idx)
                3'd0: cmd_delay_cycles = 24'd4_050_000; // 150 ms
                3'd1: cmd_delay_cycles = 24'd4_050_000; // 150 ms
                3'd6: cmd_delay_cycles = 24'd540_000;   //  20 ms
                3'd7: cmd_delay_cycles = 24'd1_350_000; //  50 ms
                default: cmd_delay_cycles = 24'd270_000;//  10 ms
            endcase
        end
    endfunction

    function [7:0] cmd_byte;
        input [2:0] idx;
        input [3:0] pos;
        begin
            cmd_byte = 8'h00;
            case (idx)
                3'd0: case (pos) 4'd0: cmd_byte=8'h05; 4'd1: cmd_byte=8'h01; 4'd2: cmd_byte=8'h00; 4'd3: cmd_byte=8'h10; default:; endcase
                3'd1: case (pos) 4'd0: cmd_byte=8'h05; 4'd1: cmd_byte=8'h11; 4'd2: cmd_byte=8'h00; 4'd3: cmd_byte=8'h36; default:; endcase
                3'd2: case (pos) 4'd0: cmd_byte=8'h15; 4'd1: cmd_byte=8'h3A; 4'd2: cmd_byte=8'h77; 4'd3: cmd_byte=8'h1F; default:; endcase
                3'd3: case (pos) 4'd0: cmd_byte=8'h15; 4'd1: cmd_byte=8'h36; 4'd2: cmd_byte=8'h00; 4'd3: cmd_byte=8'h29; default:; endcase
                3'd4: case (pos)
                    4'd0: cmd_byte=8'h39; 4'd1: cmd_byte=8'h05; 4'd2: cmd_byte=8'h00; 4'd3: cmd_byte=8'h36;
                    4'd4: cmd_byte=8'h2A; 4'd5: cmd_byte=8'h00; 4'd6: cmd_byte=8'h00; 4'd7: cmd_byte=8'h00; 4'd8: cmd_byte=8'hEF;
                    4'd9: cmd_byte=8'h48; 4'd10: cmd_byte=8'h03;
                    default:;
                endcase
                3'd5: case (pos)
                    4'd0: cmd_byte=8'h39; 4'd1: cmd_byte=8'h05; 4'd2: cmd_byte=8'h00; 4'd3: cmd_byte=8'h36;
                    4'd4: cmd_byte=8'h2B; 4'd5: cmd_byte=8'h00; 4'd6: cmd_byte=8'h00; 4'd7: cmd_byte=8'h00; 4'd8: cmd_byte=8'hEF;
                    4'd9: cmd_byte=8'h0C; 4'd10: cmd_byte=8'h08;
                    default:;
                endcase
                3'd6: case (pos) 4'd0: cmd_byte=8'h05; 4'd1: cmd_byte=8'h13; 4'd2: cmd_byte=8'h00; 4'd3: cmd_byte=8'h2A; default:; endcase
                3'd7: case (pos) 4'd0: cmd_byte=8'h05; 4'd1: cmd_byte=8'h29; 4'd2: cmd_byte=8'h00; 4'd3: cmd_byte=8'h1C; default:; endcase
                default:;
            endcase
        end
    endfunction

    // Top-level FSM states
    localparam [3:0]
        S_WAIT       = 4'd0,
        S_ESC_PRE    = 4'd1,
        S_ESC_E0     = 4'd2,
        S_ESC_E1     = 4'd3,
        S_ESC_E2     = 4'd4,
        S_ESC_E3     = 4'd5,
        S_BIT_MARK   = 4'd6,
        S_BIT_SPACE  = 4'd7,
        S_ESC_EXIT   = 4'd8,
        S_STOP_HOLD  = 4'd9;

    reg [3:0]  state      = S_WAIT;
    reg [1:0]  lpx_cnt    = 2'd0;
    reg [25:0] delay_cnt  = 26'd2_700_000; // Initial 100 ms power settle
    reg        in_frame   = 1'b0;
    reg [2:0]  cmd_idx    = 3'd0;
    reg [3:0]  cmd_pos    = 4'd0;

    // 2-stage pipelined pixel color generator (updated every clock from col_x, row_y;
    // settles in 2 clocks while each 64-clock byte is transmitted).
    reg        p1_border = 1'b0;
    reg        p1_row1   = 1'b0;
    reg        p1_row2   = 1'b0;
    reg        p1_bar    = 1'b0;
    reg        p1_gvalid = 1'b0;
    reg [2:0]  p1_ch     = 3'd0;
    reg [2:0]  p1_gx     = 3'd0;
    reg [2:0]  p1_gy     = 3'd0;
    reg [23:0] cur_rgb   = 24'h0B1730;

    // Frame row packet state
    // p_stage: 0=hdr(0..3), 1=dcs_cmd(0x2C/0x3C), 2=pixels(x=0..239, rgb=0..2), 3=crc_lo, 4=crc_hi
    reg [2:0]  p_stage    = 3'd0;
    reg [1:0]  hdr_pos    = 2'd0;
    reg [7:0]  row_y      = 8'd0;
    reg [7:0]  col_x      = 8'd0;
    reg [1:0]  rgb_ch     = 2'd0;

    always @(posedge clk_27m) begin : pixel_pipe
        reg       r1, r2, gv;
        reg [7:0] ly, lx;
        reg [2:0] ci, ch, gx, gy;
        reg [4:0] bits;

        // Stage 1: geometry & glyph coordinates
        r1 = (row_y >= 8'd58)  && (row_y < 8'd100);
        r2 = (row_y >= 8'd124) && (row_y < 8'd166);
        ly = r1 ? (row_y - 8'd58) : (row_y - 8'd124);
        if      (ly < 8'd6)  gy = 3'd0;
        else if (ly < 8'd12) gy = 3'd1;
        else if (ly < 8'd18) gy = 3'd2;
        else if (ly < 8'd24) gy = 3'd3;
        else if (ly < 8'd30) gy = 3'd4;
        else if (ly < 8'd36) gy = 3'd5;
        else                 gy = 3'd6;

        gv = 1'b0; ci = 3'd0; lx = 8'd0;
        if      (col_x >= 8'd33  && col_x < 8'd63)  begin ci = 3'd0; lx = col_x - 8'd33;  gv = 1'b1; end
        else if (col_x >= 8'd69  && col_x < 8'd99)  begin ci = 3'd1; lx = col_x - 8'd69;  gv = 1'b1; end
        else if (col_x >= 8'd105 && col_x < 8'd135) begin ci = 3'd2; lx = col_x - 8'd105; gv = 1'b1; end
        else if (col_x >= 8'd141 && col_x < 8'd171) begin ci = 3'd3; lx = col_x - 8'd141; gv = 1'b1; end
        else if (col_x >= 8'd177 && col_x < 8'd207) begin ci = 3'd4; lx = col_x - 8'd177; gv = 1'b1; end

        if      (lx < 8'd6)  gx = 3'd0;
        else if (lx < 8'd12) gx = 3'd1;
        else if (lx < 8'd18) gx = 3'd2;
        else if (lx < 8'd24) gx = 3'd3;
        else                 gx = 3'd4;

        ch = 3'd0;
        if (r1) begin
            case (ci)
                3'd0: ch = 3'd0; 3'd1: ch = 3'd1; 3'd2: ch = 3'd2; 3'd3: ch = 3'd2; 3'd4: ch = 3'd3;
                default: ch = 3'd0;
            endcase
        end else begin
            case (ci)
                3'd0: ch = 3'd4; 3'd1: ch = 3'd3; 3'd2: ch = 3'd5; 3'd3: ch = 3'd2; 3'd4: ch = 3'd6;
                default: ch = 3'd0;
            endcase
        end

        p1_border <= (col_x < 8'd5 || col_x >= 8'd235 || row_y < 8'd5 || row_y >= 8'd235);
        p1_row1   <= r1;
        p1_row2   <= r2;
        p1_bar    <= (row_y >= 8'd186 && row_y < 8'd192 && col_x >= 8'd33 && col_x < 8'd207);
        p1_gvalid <= gv;
        p1_ch     <= ch;
        p1_gx     <= gx;
        p1_gy     <= gy;

        // Stage 2: glyph ROM lookup & color selection
        bits = glyph_row(p1_ch, p1_gy);
        if (p1_border)
            cur_rgb <= 24'h38BDF8; // cyan border
        else if (p1_row1 && p1_gvalid && bits[3'd4 - p1_gx])
            cur_rgb <= 24'hFFFFFF; // white HELLO
        else if (p1_row2 && p1_gvalid && bits[3'd4 - p1_gx])
            cur_rgb <= 24'h7DD3FC; // sky cyan WORLD
        else if (p1_bar)
            cur_rgb <= 24'hFB923C; // orange accent bar
        else
            cur_rgb <= 24'h0B1730; // deep navy background
    end

    // Byte shifter & bit-serial CRC-16
    reg        sending_esc = 1'b0;
    reg [7:0]  tx_byte     = 8'h00;
    reg [2:0]  bit_idx     = 3'd0;
    reg        crc_en      = 1'b0;
    reg [15:0] crc16       = 16'hFFFF;
    reg        pkt_done    = 1'b0;

    // Advance next byte in current packet (called when bit 7 of current byte finishes)
    always @(posedge clk_27m) begin
        // Defaults
        case (state)
            S_WAIT: begin
                dsi_lp_d0p <= 1'b1;
                dsi_lp_d0n <= 1'b1;
                if (delay_cnt == 26'd0) begin
                    state   <= S_ESC_PRE;
                    lpx_cnt <= 2'd0;
                    crc16   <= 16'hFFFF;
                    crc_en  <= 1'b0;
                    pkt_done <= 1'b0;
                    if (!in_frame) begin
                        cmd_pos <= 4'd0;
                    end else begin
                        p_stage <= 3'd0;
                        hdr_pos <= 2'd0;
                        col_x   <= 8'd0;
                        rgb_ch  <= 2'd0;
                    end
                end else begin
                    delay_cnt <= delay_cnt - 26'd1;
                end
            end

            S_ESC_PRE: begin
                dsi_lp_d0p <= 1'b1;
                dsi_lp_d0n <= 1'b1;
                if (lpx_cnt == LPX_LAST) begin
                    lpx_cnt <= 2'd0;
                    state   <= S_ESC_E0;
                end else lpx_cnt <= lpx_cnt + 2'd1;
            end

            // Escape entry: LP-10 -> LP-00 -> LP-01 -> LP-00
            S_ESC_E0: begin
                dsi_lp_d0p <= 1'b1; dsi_lp_d0n <= 1'b0;
                if (lpx_cnt == LPX_LAST) begin lpx_cnt <= 2'd0; state <= S_ESC_E1; end
                else lpx_cnt <= lpx_cnt + 2'd1;
            end
            S_ESC_E1: begin
                dsi_lp_d0p <= 1'b0; dsi_lp_d0n <= 1'b0;
                if (lpx_cnt == LPX_LAST) begin lpx_cnt <= 2'd0; state <= S_ESC_E2; end
                else lpx_cnt <= lpx_cnt + 2'd1;
            end
            S_ESC_E2: begin
                dsi_lp_d0p <= 1'b0; dsi_lp_d0n <= 1'b1;
                if (lpx_cnt == LPX_LAST) begin lpx_cnt <= 2'd0; state <= S_ESC_E3; end
                else lpx_cnt <= lpx_cnt + 2'd1;
            end
            S_ESC_E3: begin
                dsi_lp_d0p <= 1'b0; dsi_lp_d0n <= 1'b0;
                if (lpx_cnt == LPX_LAST) begin
                    lpx_cnt     <= 2'd0;
                    sending_esc <= 1'b1;
                    tx_byte     <= 8'h87; // LPDT escape command
                    bit_idx     <= 3'd0;
                    crc_en      <= 1'b0;
                    state       <= S_BIT_MARK;
                end else lpx_cnt <= lpx_cnt + 2'd1;
            end

            S_BIT_MARK: begin
                // Bit 1 -> LP-10, Bit 0 -> LP-01
                dsi_lp_d0p <= tx_byte[0];
                dsi_lp_d0n <= ~tx_byte[0];
                if (lpx_cnt == LPX_LAST) begin
                    lpx_cnt <= 2'd0;
                    if (crc_en)
                        crc16 <= (crc16[0] ^ tx_byte[0]) ? ((crc16 >> 1) ^ 16'h8408) : (crc16 >> 1);
                    state <= S_BIT_SPACE;
                end else lpx_cnt <= lpx_cnt + 2'd1;
            end

            S_BIT_SPACE: begin
                dsi_lp_d0p <= 1'b0;
                dsi_lp_d0n <= 1'b0;
                if (lpx_cnt == LPX_LAST) begin
                    lpx_cnt <= 2'd0;
                    if (bit_idx != 3'd7) begin
                        tx_byte <= {1'b0, tx_byte[7:1]};
                        bit_idx <= bit_idx + 3'd1;
                        state   <= S_BIT_MARK;
                    end else begin
                        // Finished 1 byte; decide next byte or exit escape
                        bit_idx <= 3'd0;
                        if (sending_esc) begin
                            sending_esc <= 1'b0;
                            crc_en      <= 1'b0;
                            if (!in_frame) begin
                                tx_byte <= cmd_byte(cmd_idx, 4'd0);
                                cmd_pos <= 4'd1;
                            end else begin
                                tx_byte <= 8'h39; // DCS Long Write
                                p_stage <= 3'd0;
                                hdr_pos <= 2'd1;
                            end
                            state <= S_BIT_MARK;
                        end else if (!in_frame) begin
                            if (cmd_pos < cmd_len(cmd_idx)) begin
                                tx_byte <= cmd_byte(cmd_idx, cmd_pos);
                                cmd_pos <= cmd_pos + 4'd1;
                                state   <= S_BIT_MARK;
                            end else begin
                                pkt_done <= 1'b1;
                                state    <= S_ESC_EXIT;
                            end
                        end else begin
                            // Streaming frame row packet
                            case (p_stage)
                                3'd0: begin
                                    crc_en <= 1'b0;
                                    case (hdr_pos)
                                        2'd1: begin tx_byte <= 8'hD1; hdr_pos <= 2'd2; end
                                        2'd2: begin tx_byte <= 8'h02; hdr_pos <= 2'd3; end
                                        2'd3: begin tx_byte <= 8'h07; p_stage <= 3'd1; end
                                        default: p_stage <= 3'd1;
                                    endcase
                                    state <= S_BIT_MARK;
                                end
                                3'd1: begin
                                    crc16   <= 16'hFFFF;
                                    crc_en  <= 1'b1;
                                    tx_byte <= (row_y == 8'd0) ? 8'h2C : 8'h3C;
                                    p_stage <= 3'd2;
                                    rgb_ch  <= 2'd0;
                                    col_x   <= 8'd0;
                                    state   <= S_BIT_MARK;
                                end
                                3'd2: begin
                                    crc_en <= 1'b1;
                                    if (rgb_ch == 2'd0) begin
                                        tx_byte <= cur_rgb[23:16]; // R
                                        rgb_ch  <= 2'd1;
                                        state   <= S_BIT_MARK;
                                    end else if (rgb_ch == 2'd1) begin
                                        tx_byte <= cur_rgb[15:8];  // G
                                        rgb_ch  <= 2'd2;
                                        state   <= S_BIT_MARK;
                                    end else begin
                                        tx_byte <= cur_rgb[7:0];   // B
                                        rgb_ch  <= 2'd0;
                                        if (col_x == 8'd239) begin
                                            p_stage <= 3'd3;
                                        end else begin
                                            col_x   <= col_x + 8'd1;
                                        end
                                        state <= S_BIT_MARK;
                                    end
                                end
                                3'd3: begin
                                    crc_en  <= 1'b0;
                                    tx_byte <= crc16[7:0];
                                    p_stage <= 3'd4;
                                    state   <= S_BIT_MARK;
                                end
                                3'd4: begin
                                    crc_en  <= 1'b0;
                                    tx_byte <= crc16[15:8];
                                    p_stage <= 3'd5;
                                    state   <= S_BIT_MARK;
                                end
                                default: begin
                                    crc_en   <= 1'b0;
                                    pkt_done <= 1'b1;
                                    state    <= S_ESC_EXIT;
                                end
                            endcase
                        end
                    end
                end else lpx_cnt <= lpx_cnt + 2'd1;
            end

            // Exit Escape: Mark-1 (LP-10) -> Stop (LP-11)
            S_ESC_EXIT: begin
                dsi_lp_d0p <= 1'b1;
                dsi_lp_d0n <= 1'b0;
                if (lpx_cnt == LPX_LAST) begin
                    lpx_cnt <= 2'd0;
                    state   <= S_STOP_HOLD;
                end else lpx_cnt <= lpx_cnt + 2'd1;
            end

            S_STOP_HOLD: begin
                dsi_lp_d0p <= 1'b1;
                dsi_lp_d0n <= 1'b1;
                if (lpx_cnt == LPX_LAST) begin
                    lpx_cnt <= 2'd0;
                    state   <= S_WAIT;
                    if (!in_frame) begin
                        delay_cnt <= {2'd0, cmd_delay_cycles(cmd_idx)};
                        if (cmd_idx == 3'd7) begin
                            in_frame <= 1'b1;
                            row_y    <= 8'd0;
                        end else begin
                            cmd_idx <= cmd_idx + 3'd1;
                        end
                    end else begin
                        if (row_y == 8'd239) begin
                            // Re-issue CASET/RASET/repaint every 2.0 s for robustness
                            row_y     <= 8'd0;
                            in_frame  <= 1'b0;
                            cmd_idx   <= 3'd4; // CASET -> RASET -> NORON -> DISPON -> repaint
                            delay_cnt <= 26'd54_000_000; // 2.0 s
                        end else begin
                            row_y     <= row_y + 8'd1;
                            delay_cnt <= 26'd270; // 10 us gap between rows
                        end
                    end
                end else lpx_cnt <= lpx_cnt + 2'd1;
            end

            default: state <= S_WAIT;
        endcase
    end
endmodule
