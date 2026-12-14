`timescale 1ns/1ps
// P0b 最小 OSS 探针 TB（framework/fixtures/oss_probe/tb/oss_probe_tb.sv）
// 新文件，可直接改；没有生成器。用途见 framework/fixtures/oss_probe/README.md。

// 只用标准系统任务（$value$plusargs/$dumpfile/$dumpvars/$strobe/$finish/$urandom），
// 不依赖 tb_common，不调用 $srandom（Verilator 5.048 不支持，见交接记录 P0b）。
// 运行时 plusarg：
//   +SEED=<n>      TB 打印的 seed；RNG 实际播种由 Verilator 的 +verilator+seed+<n> 完成
//   +DUMP=<0|1>    dump 开关（0 不调用 $dumpfile/$dumpvars）
//   +WAVE_FILE=…   波形文件路径（FST/VCD 由编译选项 --trace-fst/--trace 决定）
//   +TC=<name>     用例标签（探针只打印，不分支）

// 同刻样例（方案 §7.3.1）：t=105ns 的 posedge 上同时发生 clk 0->1、valid_in 1->0、
// data_in 7->8->9；TB 打 SAME_EDGE 标记，readback.py 核对波形可见的沿前/沿后值。

module oss_probe_tb;

    logic clk = 1'b0;
    logic rst_n = 1'b0;
    logic        valid_in = 1'b0;
    logic [15:0] data_in = 16'h0;
    logic        start = 1'b0;

    wire ready, valid_out;
    wire [15:0] data_out;
    wire [2:0] state;
    wire [3:0] cnt;
    wire [15:0] acc0, acc1, acc2, acc3, dsp_out;
    wire [63:0] wide_q;

    oss_probe_dut dut (
        .clk(clk), .rst_n(rst_n), .valid_in(valid_in), .data_in(data_in), .start(start),
        .ready(ready), .valid_out(valid_out), .data_out(data_out), .state(state), .cnt(cnt),
        .acc0(acc0), .acc1(acc1), .acc2(acc2), .acc3(acc3), .dsp_out(dsp_out), .wide_q(wide_q)
    );

    always #5 clk = ~clk;

    // ---- dump 开关（运行时；格式由编译选项决定） ----
    integer dump_on = 1;
    string  wave_file;
    initial begin
        if (!$value$plusargs("DUMP=%d", dump_on)) dump_on = 1;
        if (dump_on && $value$plusargs("WAVE_FILE=%s", wave_file)) begin
            $dumpfile(wave_file);
            $dumpvars(0, oss_probe_tb);
        end
    end

    // ---- seed：TB 侧只打印，实际 RNG 播种在 Verilator 运行时 ----
    int unsigned seed = 7;
    initial begin
        if (!$value$plusargs("SEED=%d", seed)) seed = 7;
        $display("PROBE_SEED seed=%0d", seed);
    end

    string tc_name;
    initial begin
        if (!$value$plusargs("TC=%s", tc_name)) tc_name = "probe_tc_all";
        $display("PROBE_TC tc=%s", tc_name);
    end

    // ---- 每拍后值快照（$strobe 在时间步末尾打印、$time 仍是沿时刻：post 口径） ----
    integer beat_cnt = 0;
    task beat_print;
        $strobe("BEAT t=%0t clk=%0d valid_in=%0d data_in=%0h ready=%0d valid_out=%0d data_out=%0h state=%0d cnt=%0h acc0=%0h acc1=%0h acc2=%0h acc3=%0h dsp_out=%0h wide=%0h",
                $time, clk, valid_in, data_in, ready, valid_out, data_out, state, cnt,
                acc0, acc1, acc2, acc3, dsp_out, wide_q);
        beat_cnt = beat_cnt + 1;
    endtask
    always @(posedge clk) if (rst_n) beat_print();

    // ---- 激励：固定段（含同刻样例） + 随机段（seed 可复算） ----
    int unsigned digest = 32'h1234_5678;
    initial begin
        rst_n = 1'b0;
        repeat (4) @(posedge clk);
        #1 rst_n = 1'b1;

        // 固定握手段：每拍后驱动，data = 1..6；第 6 拍后再把 7 停在线上（t=96ns）
        for (int i = 1; i <= 6; i++) begin
            @(posedge clk); #1;
            valid_in = 1'b1;
            data_in  = i[15:0];
        end
        data_in = 16'h7;

        // 走到 t=105ns 的 posedge，在同一时间步写：valid_in 1->0、data_in 7->8->9
        while (($time < 105)) @(posedge clk);
        $display("SAME_EDGE t=%0t valid_in=1->0 data_in=7->8->9", $time);
        valid_in = 1'b0;
        data_in  = 16'h8;
        data_in  = 16'h9;

        // 随机段：16 拍 $urandom，digest 记录激励摘要供同 seed 复算比对
        $display("RANDOM_BEGIN seed=%0d", seed);
        for (int i = 0; i < 16; i++) begin
            @(posedge clk); #1;
            valid_in = 1'b1;
            data_in  = $urandom;
            digest = digest * 33 + data_in;
        end
        @(posedge clk); #1 valid_in = 1'b0;
        repeat (2) @(posedge clk);
        #1;  // 让最后一拍的 $strobe 先打印，BEATS 计数才是完整值

        $display("STIM_DIGEST digest=%0h", digest);
        $display("BEATS beats=%0d", beat_cnt);
        if (beat_cnt < 20) $display("CHECK FAIL: too few beats (%0d)", beat_cnt);
        else $display("CHECK PASS: beats=%0d", beat_cnt);
        $display("============================================================");
        $display("       RESULT       : %s", (beat_cnt >= 20) ? "PASS" : "FAIL");
        $display("============================================================");
        $finish;
    end

    // start 脉冲：t≈36 后拉高一拍（与握手段独立，只驱动 FSM 到 RUN）
    initial begin
        @(posedge rst_n);
        repeat (2) @(posedge clk); #1;
        start = 1'b1;
        @(posedge clk); #1;
        start = 1'b0;
    end

endmodule