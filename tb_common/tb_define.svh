/*========================================FILE_HEADER=====================================
# Filename: tb_define.svh
# Author:   vick
# email：   ykun@yk9811.com
# 是否可综合：否
#-----------------------------------------------------------------------------------------
# VERSION      DATE           AUTHOR           DESCRIPTION
#   1.0     2026-08-01        vick             initial
#
#-----------------------------------------------------------------------------------------
# Description:
        轻量级 UVM 风格自测平台框架 - 公共宏定义（无类）
        提供：时钟周期/超时/日志级别默认值、四级日志打印宏、
              测试用例标记宏、仿真超时骨架宏
        使用方式：本文件由 tb_pkg.sv 与 sim_top 直接 `include 引入
#-----------------------------------------------------------------------------------------
=========================================FILE_HEADER====================================*/
`ifndef TB_DEFINE_SVH
`define TB_DEFINE_SVH

//======================== 默认参数宏 =================================
`define TB_CLK_PERIOD   10              //默认时钟周期(ns)
`define TB_TIMEOUT_NS   1000000000      //默认仿真超时(ns)，即1s
`ifndef TB_LOG_LEVEL
`define TB_LOG_LEVEL    2               //日志级别：0=ERROR 1=WARN 2=INFO 3=DEBUG（可编译命令行 +define+TB_LOG_LEVEL=3 覆盖）
`endif

//----------- 仿真超时默认值 ------------
// 超时块骨架宏 TB_TIMEOUT_INIT 使用 TB_TIMEOUT_NS 作为默认超时值，
// 仿真命令行可通过 plusarg 覆盖（见 TB_TIMEOUT_INIT 说明）

//----------- 波形 dump 标签默认值 ------------
// TB_CASE_BEGIN 宏在 DEBUG_CODE_EN 开启时切换波形文件，文件名前缀由 TB_DUMP_TAG 指定。
// 默认值 "wave"，无需在 sim_top 中定义；
// 自定义前缀时编译命令行 +define+TB_DUMP_TAG="<tag>" 覆盖（ifndef 保护，命令行定义优先）
//
// 波形格式只支持 VCD/FST（开源剖面）：
//   未定义 TB_DUMP_FST → VCD，文件名 <TB_DUMP_TAG>_case<N>.vcd
//   定义 TB_DUMP_FST（Verilator --trace-fst）→ FST，扩展名 .fst
`ifndef TB_DUMP_TAG
`define TB_DUMP_TAG    "wave"
`endif

//----------- 随机种子播种适配（开源仿真器不执行商业 $srandom） ------------
// 用法：sim_top 的用例启动 initial 里声明 `int seed;`，读 +SEED= 后写一行 `TB_SEED_INIT。
// 商业工具（未定义 VERILATOR）：保留原 $srandom(seed) 语义。
// 开源工具：RNG 由命令行 +verilator+seed+<n> 播种；TB 只打印实际 seed（+SEED= 与运行时值
// 由驱动保证一致），同工具/同版本/同输入/同 seed 可复算（方案 §6.3）。
// 注意：Verilator 拒绝 seed=0（Argument '+verilator+seed+' must be >0），调用方须显式取非零 seed。
`ifdef VERILATOR
`define TB_SEED_INIT \
    if ($value$plusargs("SEED=%d", seed)) begin \
        $display("TB_SEED seed=%0d (verilator runtime seed)", seed); \
    end
`else
`define TB_SEED_INIT \
    if ($value$plusargs("SEED=%d", seed)) begin \
        $srandom(seed); \
    end
`endif
 
//======================== 日志打印宏 =================================
// 四级日志：ERROR(0)/WARN(1)/INFO(2)/DEBUG(3)，按 TB_LOG_LEVEL 过滤
// 用法：`TB_INFO("case 1 done") 或 `TB_INFO($sformatf("value=%0d", val))
// msg 为字符串表达式（字面量或 $sformatf 结果），支持任意格式参数
// ERROR 不可屏蔽，始终打印
// 统一采用"单参数 msg"形式（消息为字符串表达式），功能与变参形式等价且更健壮

//----------- ERROR：错误信息（不可屏蔽） ------------
`define TB_ERROR(msg) \
    $display("ERROR: %t - %s", $time, msg)

//----------- WARN：警告信息（TB_LOG_LEVEL>=1 打印） ------------
`define TB_WARN(msg) \
    if (`TB_LOG_LEVEL >= 1) begin \
        $display("WARN:  %t - %s", $time, msg); \
    end

//----------- INFO：普通信息（TB_LOG_LEVEL>=2 打印） ------------
`define TB_INFO(msg) \
    if (`TB_LOG_LEVEL >= 2) begin \
        $display("INFO:  %t - %s", $time, msg); \
    end

//----------- DEBUG：调试信息（TB_LOG_LEVEL>=3 打印） ------------
`define TB_DEBUG(msg) \
    if (`TB_LOG_LEVEL >= 3) begin \
        $display("DEBUG: %t - %s", $time, msg); \
    end

//======================== 测试用例标记宏 =================================
// 每个用例进入/结束必须打印时间标记（见 rules/tb.md 6.2 节），并可用 DEBUG_CODE_EN
// 控制按用例切换波形文件
// 注意：宏体中的 `ifdef DEBUG_CODE_EN 在宏定义处求值（IEEE 1800 标准行为），
//       因此启用调试波形切换时，需在编译命令行传入 +define+DEBUG_CODE_EN
//       （TB_DUMP_TAG 未定义时使用默认 "wave"，可用 +define+TB_DUMP_TAG="<tag>" 覆盖）

//----------- 用例开始标记 ------------
// 用法：`TB_CASE_BEGIN("TC1: basic test")
//       `TB_CASE_BEGIN($sformatf("TC%0d: test", i))   // 参数化用例名
// DEBUG_CODE_EN 开启时按用例切换波形文件（g_case_cnt 递增，文件名 <TB_DUMP_TAG>_case<N>.<ext>）
// 切换序列：关闭 dump → 切文件 → 开启 dump（VCD/FST 同一组系统任务）：
//   VCD （未定义 TB_DUMP_FST）：$dumpoff     → $dumpfile → $dumpvars() → $dumpon
//   FST （定义 TB_DUMP_FST，Verilator --trace-fst）：同上，扩展名 .fst
// 运行时开关（方案 §6.1/§6.4）：+DUMP=0 跳过整个 dump 块（on-fail 重放用同一可执行文件、
// 只改这个开关，不重新编译）；+WAVE_FILE=<前缀> 让文件名为 <前缀>.<ext>（驱动按
// module/variant/case/seed 给唯一前缀），缺省仍为 <TB_DUMP_TAG>_case<N>.<ext>。
// 说明：
//   1. $dumpvars() 无参形式表示「记录全部信号」，不可省略
//      （旧商业工具实测：未调用时 $dumpfile 不创建文件）
`define TB_CASE_BEGIN(tc_name) \
    $display("INFO: %t - [CASE_START] %s", $time, tc_name); \
`ifdef DEBUG_CODE_EN \
    tb_pkg::g_case_cnt = tb_pkg::g_case_cnt + 1; \
    if (tb_pkg::tb_dump_on()) begin \
        $dumpoff; \
        $dumpfile(tb_pkg::tb_dump_path(`TB_DUMP_TAG, tb_pkg::g_case_cnt)); \
        $dumpvars(); \
        $dumpon; \
    end \
`endif

//----------- 用例结束标记 ------------
// 用法：`TB_CASE_END("TC1: basic test", pass_cnt, fail_cnt)
`define TB_CASE_END(tc_name, pass_cnt, fail_cnt) \
    $display("INFO: %t - [CASE_END]   %s pass=%0d fail=%0d", $time, tc_name, pass_cnt, fail_cnt)

//======================== 仿真超时控制宏 =================================
// TB_TIMEOUT_INIT 展开为完整 initial 超时块骨架，sim_top 中直接调用一次即可：
//     `TB_TIMEOUT_INIT
// 默认超时 TB_TIMEOUT_NS(1s)；仿真命令行可用 plusarg 覆盖（单位 us）：
//     ./simv +TB_TIMEOUT_US=2000000            // 2s
// 超时触发时打印 ERROR 级信息并以 $finish(1) 强制结束，防止卡死仿真
`define TB_TIMEOUT_INIT \
    initial begin \
        longint tb_timeout_us; \
        tb_timeout_us = `TB_TIMEOUT_NS / 1000; \
        if ($value$plusargs("TB_TIMEOUT_US=%0d", tb_timeout_us)) begin \
            /* plusarg 覆盖默认超时值 */ \
        end \
        #(tb_timeout_us * 1000); \
        $display("============================================================"); \
        `TB_ERROR($sformatf("SIMULATION TIMEOUT at %0t! Test appears to be stuck.", $time)); \
        $display("       timeout_us = %0d us", tb_timeout_us); \
        $display("============================================================"); \
        $finish(1); \
    end

`endif
