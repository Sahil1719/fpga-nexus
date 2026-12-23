
module nexus_blink (
    input  wire clk_125mhz,
    output wire led
);

    // 125 MHz clock
    // Toggle LED every 0.5 seconds
    // Full ON/OFF cycle = 1 second

    localparam [25:0] HALF_PERIOD = 26'd62_500_000;

    reg [25:0] counter = 26'd0;
    reg led_reg = 1'b0;

    always @(posedge clk_125mhz) begin
        if (counter == HALF_PERIOD - 1'b1) begin
            counter <= 26'd0;
            led_reg <= ~led_reg;
        end
        else begin
            counter <= counter + 1'b1;
        end
    end

    assign led = led_reg;

endmodule
