// SPDX-License-Identifier: GPL-2.0
#include <linux/limits.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/property.h>
#include <linux/slab.h>
#include <sound/pcm_params.h>
#include <sound/soc.h>

#define ARTEMIS_CS4282P_DIAG_VERSION "2026-07-08-1"
#define ARTEMIS_CS4282P_DEFAULT_MCLK_HZ 24576000U
#define ARTEMIS_CS4282P_DEFAULT_SAMPLE_RATE 48000U
#define ARTEMIS_CS4282P_CHANNELS 2U
#define ARTEMIS_CS4282P_BCLK_RATIO 64U

/*
 * These values are part of the upstream CS530x codec driver's component
 * clock API, but not a public kernel header.
 */
#define CS530X_SYSCLK_SRC_PLL 1
#define CS530X_PLL_SRC_MCLK 1

struct artemis_cs4282p_priv {
	struct snd_soc_card card;
	struct snd_soc_dai_link link;

	struct snd_soc_dai_link_component cpu;
	struct snd_soc_dai_link_component codec;
	struct snd_soc_dai_link_component platform;

	struct device_node *i2s_np;
	struct device_node *codec_np;

	unsigned int mclk_hz;
	unsigned int sample_rate;
};

static unsigned int artemis_cs4282p_rates[] = {
	ARTEMIS_CS4282P_DEFAULT_SAMPLE_RATE,
};

static struct snd_pcm_hw_constraint_list artemis_cs4282p_rate_constraint = {
	.count = ARRAY_SIZE(artemis_cs4282p_rates),
	.list = artemis_cs4282p_rates,
};

static int artemis_cs4282p_set_fmt(struct snd_soc_dai *dai, unsigned int fmt)
{
	return snd_soc_dai_set_fmt(dai, fmt);
}

static int artemis_cs4282p_set_cpu_bclk_ratio(struct snd_soc_dai *dai)
{
	int ret;

	ret = snd_soc_dai_set_bclk_ratio(dai, ARTEMIS_CS4282P_BCLK_RATIO);
	if (ret == -ENOTSUPP)
		return 0;

	return ret;
}

static int artemis_cs4282p_configure_runtime(struct snd_soc_pcm_runtime *rtd)
{
	struct artemis_cs4282p_priv *priv =
		snd_soc_card_get_drvdata(rtd->card);
	struct snd_soc_dai *cpu_dai = snd_soc_rtd_to_cpu(rtd, 0);
	struct snd_soc_dai *codec_dai = snd_soc_rtd_to_codec(rtd, 0);
	struct snd_soc_component *codec_component;
	int ret;

	if (!cpu_dai || !codec_dai || !codec_dai->component)
		return -EINVAL;

	codec_component = codec_dai->component;

	dev_info(rtd->dev,
		 "configure_runtime link=%s cpu_dai=%s codec_dai=%s mclk=%u sample_rate=%u\n",
		 rtd->dai_link->name ?: "unknown",
		 cpu_dai->name ?: "unknown",
		 codec_dai->name ?: "unknown",
		 priv->mclk_hz,
		 priv->sample_rate);

	ret = artemis_cs4282p_set_fmt(cpu_dai,
				      SND_SOC_DAIFMT_I2S |
				      SND_SOC_DAIFMT_NB_NF |
				      SND_SOC_DAIFMT_BC_FC);
	if (ret) {
		dev_err(rtd->dev, "cpu set_fmt failed: %d\n", ret);
		return ret;
	}

	ret = artemis_cs4282p_set_fmt(codec_dai,
				      SND_SOC_DAIFMT_I2S |
				      SND_SOC_DAIFMT_NB_NF |
				      SND_SOC_DAIFMT_BP_FP);
	if (ret) {
		dev_err(rtd->dev, "codec set_fmt failed: %d\n", ret);
		return ret;
	}

	ret = artemis_cs4282p_set_cpu_bclk_ratio(cpu_dai);
	if (ret) {
		dev_err(rtd->dev, "cpu set_bclk_ratio failed: %d\n", ret);
		return ret;
	}

	ret = snd_soc_component_set_sysclk(codec_component, 0,
					   CS530X_SYSCLK_SRC_PLL, 0,
					   SND_SOC_CLOCK_IN);
	if (ret) {
		dev_err(rtd->dev, "codec set_sysclk PLL failed: %d\n", ret);
		return ret;
	}

	ret = snd_soc_component_set_pll(codec_component, 0,
					CS530X_PLL_SRC_MCLK,
					priv->mclk_hz, 0);
	if (ret) {
		dev_err(rtd->dev, "codec set_pll MCLK failed: %d\n", ret);
		return ret;
	}

	dev_info(rtd->dev,
		 "configured CS4282P as I2S clock provider mclk=%u sample_rate=%u bclk_ratio=%u\n",
		 priv->mclk_hz,
		 priv->sample_rate,
		 ARTEMIS_CS4282P_BCLK_RATIO);

	return 0;
}

static int artemis_cs4282p_link_init(struct snd_soc_pcm_runtime *rtd)
{
	return artemis_cs4282p_configure_runtime(rtd);
}

static int artemis_cs4282p_startup(struct snd_pcm_substream *substream)
{
	struct snd_soc_pcm_runtime *rtd = substream->private_data;
	struct artemis_cs4282p_priv *priv =
		snd_soc_card_get_drvdata(rtd->card);
	struct snd_pcm_runtime *runtime = substream->runtime;
	int ret;

	artemis_cs4282p_rates[0] = priv->sample_rate;

	ret = snd_pcm_hw_constraint_list(runtime, 0,
					 SNDRV_PCM_HW_PARAM_RATE,
					 &artemis_cs4282p_rate_constraint);
	if (ret)
		return ret;

	ret = snd_pcm_hw_constraint_minmax(runtime,
					   SNDRV_PCM_HW_PARAM_CHANNELS,
					   ARTEMIS_CS4282P_CHANNELS,
					   ARTEMIS_CS4282P_CHANNELS);
	if (ret)
		return ret;

	ret = snd_pcm_hw_constraint_mask64(runtime,
					   SNDRV_PCM_HW_PARAM_FORMAT,
					   SNDRV_PCM_FMTBIT_S32_LE);
	if (ret)
		return ret;

	dev_info(rtd->dev,
		 "startup link=%s stream=%d constrained rate=%u channels=%u format=S32_LE\n",
		 rtd->dai_link->name ?: "unknown",
		 substream->stream,
		 priv->sample_rate,
		 ARTEMIS_CS4282P_CHANNELS);

	return 0;
}

static int artemis_cs4282p_hw_params(struct snd_pcm_substream *substream,
				     struct snd_pcm_hw_params *params)
{
	struct snd_soc_pcm_runtime *rtd = substream->private_data;
	struct artemis_cs4282p_priv *priv =
		snd_soc_card_get_drvdata(rtd->card);

	dev_info(rtd->dev,
		 "hw_params link=%s stream=%d rate=%u channels=%u width=%u format=%u\n",
		 rtd->dai_link->name ?: "unknown",
		 substream->stream,
		 params_rate(params),
		 params_channels(params),
		 params_width(params),
		 params_format(params));

	if (params_rate(params) != priv->sample_rate ||
	    params_channels(params) != ARTEMIS_CS4282P_CHANNELS ||
	    params_format(params) != SNDRV_PCM_FORMAT_S32_LE)
		return -EINVAL;

	return artemis_cs4282p_configure_runtime(rtd);
}

static const struct snd_soc_ops artemis_cs4282p_ops = {
	.startup = artemis_cs4282p_startup,
	.hw_params = artemis_cs4282p_hw_params,
};

static void artemis_cs4282p_put_nodes(void *data)
{
	struct artemis_cs4282p_priv *priv = data;

	of_node_put(priv->i2s_np);
	of_node_put(priv->codec_np);
}

static int artemis_cs4282p_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct artemis_cs4282p_priv *priv;
	int ret;

	priv = devm_kzalloc(dev, sizeof(*priv), GFP_KERNEL);
	if (!priv)
		return -ENOMEM;

	priv->mclk_hz = ARTEMIS_CS4282P_DEFAULT_MCLK_HZ;
	priv->sample_rate = ARTEMIS_CS4282P_DEFAULT_SAMPLE_RATE;
	device_property_read_u32(dev, "mclk-frequency", &priv->mclk_hz);
	device_property_read_u32(dev, "sample-rate", &priv->sample_rate);

	if (priv->mclk_hz != ARTEMIS_CS4282P_DEFAULT_MCLK_HZ)
		return dev_err_probe(dev, -EINVAL,
				     "unsupported mclk-frequency %u\n",
				     priv->mclk_hz);

	if (priv->sample_rate != ARTEMIS_CS4282P_DEFAULT_SAMPLE_RATE)
		return dev_err_probe(dev, -EINVAL,
				     "unsupported sample-rate %u\n",
				     priv->sample_rate);

	priv->i2s_np = of_parse_phandle(dev->of_node, "i2s-controller", 0);
	priv->codec_np = of_parse_phandle(dev->of_node, "audio-codec", 0);

	if (!priv->i2s_np || !priv->codec_np) {
		ret = -EINVAL;
		dev_err(dev, "missing i2s-controller or audio-codec phandle\n");
		goto err_put_nodes;
	}

	ret = devm_add_action_or_reset(dev, artemis_cs4282p_put_nodes, priv);
	if (ret)
		return ret;

	dev_info(dev,
		 "Artemis CS4282P probe diag=%s i2s_np=%pOF codec_np=%pOF mclk=%u sample_rate=%u\n",
		 ARTEMIS_CS4282P_DIAG_VERSION,
		 priv->i2s_np,
		 priv->codec_np,
		 priv->mclk_hz,
		 priv->sample_rate);

	priv->card.owner = THIS_MODULE;
	priv->card.dev = dev;
	priv->card.dai_link = &priv->link;
	priv->card.num_links = 1;
	priv->card.fully_routed = false;

	ret = snd_soc_of_parse_card_name(&priv->card, "model");
	if (ret)
		priv->card.name = "CS4282P";

	priv->link.name = "CS4282P I2S";
	priv->link.stream_name = "CS4282P PCM";
	priv->link.dai_fmt = SND_SOC_DAIFMT_I2S |
			     SND_SOC_DAIFMT_NB_NF |
			     SND_SOC_DAIFMT_CBP_CFP;
	priv->link.init = artemis_cs4282p_link_init;
	priv->link.ops = &artemis_cs4282p_ops;

	priv->link.cpus = &priv->cpu;
	priv->link.num_cpus = 1;
	priv->link.platforms = &priv->platform;
	priv->link.num_platforms = 1;
	priv->link.codecs = &priv->codec;
	priv->link.num_codecs = 1;

	priv->cpu.of_node = priv->i2s_np;
	priv->platform.of_node = priv->i2s_np;
	priv->codec.of_node = priv->codec_np;
	priv->codec.dai_name = "cs530x-dai";

	platform_set_drvdata(pdev, priv);
	snd_soc_card_set_drvdata(&priv->card, priv);

	ret = devm_snd_soc_register_card(dev, &priv->card);
	if (ret)
		return dev_err_probe(dev, ret, "failed to register card\n");

	dev_info(dev, "Artemis CS4282P sound card registered\n");
	return 0;

err_put_nodes:
	of_node_put(priv->i2s_np);
	of_node_put(priv->codec_np);
	return ret;
}

static const struct of_device_id artemis_cs4282p_of_match[] = {
	{ .compatible = "trinitylabs,artemis-cs4282p" },
	{ }
};
MODULE_DEVICE_TABLE(of, artemis_cs4282p_of_match);

static struct platform_driver artemis_cs4282p_driver = {
	.driver = {
		.name = "artemis-cs4282p",
		.of_match_table = artemis_cs4282p_of_match,
	},
	.probe = artemis_cs4282p_probe,
};
module_platform_driver(artemis_cs4282p_driver);

MODULE_AUTHOR("Harry");
MODULE_DESCRIPTION("Artemis CS4282P ASoC machine driver");
MODULE_LICENSE("GPL");
