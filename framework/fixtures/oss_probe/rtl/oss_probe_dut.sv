// P0b 最小 OSS 探针 DUT（framework/fixtures/oss_probe/rtl/oss_probe_dut.sv）
// 新文件，可直接改；没有生成器。用途见 framework/fixtures/oss_probe/README.md。
`timescale 1ns/1ps

// 一个模块覆盖 FIFO 握手、三态 FSM、两拍 DSP 流水、generate/数组累加器与 >32bit 总线。
// 全部二态可综合，无 initial、无随机，Verilator 5.048 可直接编译（不需 --bbox-sys）。
module oss_probe_dut #(
    parameter int NW = 4
) (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        valid_in,
    input  logic [15:0] data_in,
    input  logic        start,
    output logic        ready,
    output logic        valid_out,
    output logic [15:0] data_out,
    output logic [2:0]  state,
    output logic [3:0]  cnt,
    output logic [15:0] acc0,
    output logic [15:0] acc1,
    output logic [15:0] acc2,
    output logic [15:0] acc3,
    output logic [15:0] dsp_out,
    output logic [63:0] wide_q
);

    // ---- FIFO 握手：一拍深 skid，ready=可收；valid_out/data_out 下一拍出 ----
    logic        pend_q;
    logic [15:0] hold_q;
    assign ready     = ~pend_q;
    assign valid_out = pend_q;
    assign data_out  = hold_q;
    wire accept = valid_in & ready;

    // ---- FSM：IDLE -> RUN -> DONE ----
    localparam logic [2:0] ST_IDLE = 3'd0, ST_RUN = 3'd1, ST_DONE = 3'd2;
    logic [2:0] st_q;
    assign state = st_q;

    // ---- 计数器：RUN 期间每收一拍加一，到 4'hF 停 ----
    logic [3:0] cnt_q;
    assign cnt = cnt_q;

    // ---- generate/数组：四个 16bit 累加器 ----
    logic [15:0] acc [0:NW-1];
    assign acc0 = acc[0];
    assign acc1 = acc[1];
    assign acc2 = acc[2];
    assign acc3 = acc[3];
    genvar gi;
    generate
        for (gi = 0; gi < NW; gi++) begin : g_acc
            always_ff @(posedge clk or negedge rst_n) begin
                if (!rst_n) acc[gi] <= 16'h0;
                else if (accept) acc[gi] <= acc[gi] + data_in + gi[15:0];
            end
        end
    endgenerate

    // ---- DSP 两拍流水：mult -> add ----
    logic [31:0] mult_q;
    logic [15:0] add_q;
    assign dsp_out = add_q;

    // ---- 宽总线（64bit，跨 32bit 边界）取值口径探针 ----
    logic [63:0] wide_r;
    assign wide_q = wide_r;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            pend_q <= 1'b0;
            hold_q <= 16'h0;
            st_q   <= ST_IDLE;
            cnt_q  <= 4'h0;
            mult_q <= 32'h0;
            add_q  <= 16'h0;
            wide_r <= 64'h0;
        end else begin
            pend_q <= accept;
            hold_q <= data_in;
            case (st_q)
                ST_IDLE: st_q <= start ? ST_RUN : ST_IDLE;
                ST_RUN:  st_q <= (cnt_q == 4'hF) ? ST_DONE : ST_RUN;
                default: st_q <= ST_DONE;
            endcase
            if (st_q == ST_IDLE) cnt_q <= 4'h0;
            else if (accept && (cnt_q != 4'hF)) cnt_q <= cnt_q + 4'h1;
            if (accept) mult_q <= data_in * 16'h0003;
            add_q <= mult_q[15:0] + 16'h0001;
            if (accept) wide_r <= {wide_r[55:0], data_in};
        end
    end

endmodule