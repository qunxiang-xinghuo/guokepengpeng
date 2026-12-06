#!/system/bin/sh
# 果壳碰碰 · 常驻大模型进程
# 从标准输入一行一行读指令：普通文本 = 提问；reset = 清空上下文；exit = 退出
# 模型只加载一次，由 brain.py 通过管道驱动
LLM_BASE="${BPU_LLM_DIR:-/data/bpu_llm}"
MODEL_ID="${GUOKE_MODEL:-deepseek_r1_qwen_1.5b_q4}"
MODEL_DIR="${LLM_BASE}/s100/${MODEL_ID}"
CFG="${MODEL_DIR}/config"
OELLM_BIN="${LLM_BASE}/oellm/bin/oellm_run"
OELLM_LIB="${LLM_BASE}/oellm/lib"
GLIBC_LIB="${LLM_BASE}/glibc/lib"
RUNNER="${LLM_BASE}/bin/run_oellm_glibc"
export LC_ALL=C
# 由 Python(/system/bin/run) 启动时会继承 ROS 的库路径，会让 oellm_run 加载到错误的库，必须清掉
unset LD_LIBRARY_PATH LD_PRELOAD
export PATH=/system/bin:/vendor/bin:/system/xbin:/usr/bin:/bin

. /vendor/bin/bpu_common || exit 1
bpu_prepare_core force || exit 1
bpu_export_env

# 用自己的一份模型配置：把随机温度调低，小模型会更听话（系统目录里的原文件不动）
OWN_CFG=/data/guoke/model_cfg
if [ ! -f "${OWN_CFG}/generation_config.json" ] || ! grep -q '"temperature": 0.3' "${OWN_CFG}/generation_config.json"; then
	mkdir -p "${OWN_CFG}"
	cp -f "${CFG}"/* "${OWN_CFG}/" 2>/dev/null
	sed -i 's/"temperature": 0.6/"temperature": 0.3/; s/"top_p": 0.95/"top_p": 0.8/' "${OWN_CFG}/generation_config.json" 2>/dev/null
fi
[ -f "${OWN_CFG}/config.json" ] && CFG="${OWN_CFG}"

HBM=$(ls "${MODEL_DIR}"/*.hbm 2>/dev/null | head -1)
case "${MODEL_ID}" in
	deepseek_r1_qwen_*) MODEL_TYPE=1; TMPL="${CFG}/DeepSeek_R1_Distill_Qwen_1.5B.jinja" ;;
	qwen2_5_*)          MODEL_TYPE=7; TMPL="${CFG}/Qwen2.5_1.5B_Instruct.jinja" ;;
	*) MODEL_TYPE=1; TMPL="" ;;
esac

if [ -n "${TMPL}" ] && [ -f "${TMPL}" ]; then
	exec "${RUNNER}" "${OELLM_BIN}" "${GLIBC_LIB}" "${OELLM_LIB}" -- \
		--hbm_path "${HBM}" \
		--tokenizer_dir "${CFG}" \
		--config_path "${CFG}/config.json" \
		--template_path "${TMPL}" \
		--model_type "${MODEL_TYPE}" \
		--bpu_core 0
fi
exec "${RUNNER}" "${OELLM_BIN}" "${GLIBC_LIB}" "${OELLM_LIB}" -- \
	--hbm_path "${HBM}" \
	--tokenizer_dir "${CFG}" \
	--config_path "${CFG}/config.json" \
	--model_type "${MODEL_TYPE}" \
	--bpu_core 0
