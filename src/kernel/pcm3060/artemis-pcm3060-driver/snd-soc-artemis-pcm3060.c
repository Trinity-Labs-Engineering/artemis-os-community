// SPDX-License-Identifier: GPL-2.0
#include <linux/module.h>
#include <linux/of.h>
#include <linux/of_device.h>
#include <linux/platform_device.h>
#include <linux/slab.h>
#include <linux/minmax.h>
#include <linux/limits.h>
#include <sound/pcm_params.h>
#include <sound/soc.h>
#include <linux/clk.h>


#define ARTEMIS_PCM3060_DIAG_VERSION "2026-04-21-diag-4"
#define ARTEMIS_PCM3060_MCLK_HZ 12288000U
#define ARTEMIS_PCM3060_TDM_SLOTS 2U
#define ARTEMIS_PCM3060_TDM_SLOT_WIDTH 32U
#define ARTEMIS_PCM3060_TDM_MASK 0x3U
#define ARTEMIS_PCM3060_BCLK_RATIO \
	(ARTEMIS_PCM3060_TDM_SLOTS * ARTEMIS_PCM3060_TDM_SLOT_WIDTH)

struct artemis_pcm3060_priv {
	struct snd_soc_card card;
	struct snd_soc_dai_link links[2];

	struct snd_soc_dai_link_component cpus[2];
	struct snd_soc_dai_link_component codecs[2];
	struct snd_soc_dai_link_component platforms[2];

	struct device_node *i2s_np;
	struct device_node *codec_np;

	struct clk *mclk;
};

static const struct snd_pcm_hardware artemis_pcm3060_fallback_hw[] = {
	[SNDRV_PCM_STREAM_PLAYBACK] = {
		.info = SNDRV_PCM_INFO_MMAP |
			SNDRV_PCM_INFO_MMAP_VALID |
			SNDRV_PCM_INFO_INTERLEAVED |
			SNDRV_PCM_INFO_RESUME |
			SNDRV_PCM_INFO_PAUSE,
		.buffer_bytes_max = SIZE_MAX,
		.period_bytes_min = 32,
		.period_bytes_max = 262144,
		.periods_min = 2,
		.periods_max = UINT_MAX,
		.fifo_size = 2,
	},
	[SNDRV_PCM_STREAM_CAPTURE] = {
		.info = SNDRV_PCM_INFO_MMAP |
			SNDRV_PCM_INFO_MMAP_VALID |
			SNDRV_PCM_INFO_INTERLEAVED |
			SNDRV_PCM_INFO_RESUME |
			SNDRV_PCM_INFO_PAUSE,
		.buffer_bytes_max = SIZE_MAX,
		.period_bytes_min = 32,
		.period_bytes_max = 262144,
		.periods_min = 2,
		.periods_max = UINT_MAX,
		.fifo_size = 0,
	},
};

static void artemis_pcm3060_log_stream_caps(struct device *dev,
					    const char *phase,
					    const char *side,
					    struct snd_soc_dai *dai,
					    int stream)
{
	const struct snd_soc_pcm_stream *caps;
	const char *stream_name;

	if (!dai) {
		dev_info(dev, "%s %s: missing DAI for stream=%d\n",
			 phase, side, stream);
		return;
	}

	if (!dai->driver) {
		dev_info(dev, "%s %s: DAI %s has no driver for stream=%d\n",
			 phase, side, dai->name ?: "unknown", stream);
		return;
	}

	caps = snd_soc_dai_get_pcm_stream(dai, stream);
	stream_name = (stream == SNDRV_PCM_STREAM_PLAYBACK) ?
		"playback" : "capture";
	dev_info(dev,
		 "%s %s %s: dai=%s id=%d probed=%u active=%u formats=0x%llx rates=0x%x rate_min=%u rate_max=%u channels=%u-%u sig_bits=%u tdm_mask=0x%x\n",
		 phase,
		 side,
		 stream_name,
		 dai->name ?: "unknown",
		 dai->id,
		 dai->probed,
		 dai->stream[stream].active,
		 caps ? (unsigned long long)caps->formats : 0ULL,
		 caps ? caps->rates : 0U,
		 caps ? caps->rate_min : 0U,
		 caps ? caps->rate_max : 0U,
		 caps ? caps->channels_min : 0U,
		 caps ? caps->channels_max : 0U,
		 caps ? caps->sig_bits : 0U,
		 snd_soc_dai_tdm_mask_get(dai, stream));
}

static void artemis_pcm3060_log_runtime_caps(struct snd_soc_pcm_runtime *rtd,
					     const char *phase,
					     int stream)
{
	struct snd_soc_dai *cpu_dai = snd_soc_rtd_to_cpu(rtd, 0);
	struct snd_soc_dai *codec_dai = snd_soc_rtd_to_codec(rtd, 0);

	artemis_pcm3060_log_stream_caps(rtd->dev, phase, "cpu", cpu_dai, stream);
	artemis_pcm3060_log_stream_caps(rtd->dev, phase, "codec", codec_dai, stream);
}

static void artemis_pcm3060_log_runtime_hw(struct snd_soc_pcm_runtime *rtd,
					   struct snd_pcm_runtime *runtime,
					   const char *phase,
					   int stream)
{
	dev_info(rtd->dev,
		 "%s runtime_hw stream=%d info=0x%x formats=0x%llx rates=0x%x rate=%u-%u channels=%u-%u buffer=%zu period=%zu-%zu periods=%u-%u fifo=%zu\n",
		 phase,
		 stream,
		 runtime->hw.info,
		 (unsigned long long)runtime->hw.formats,
		 runtime->hw.rates,
		 runtime->hw.rate_min,
		 runtime->hw.rate_max,
		 runtime->hw.channels_min,
		 runtime->hw.channels_max,
		 runtime->hw.buffer_bytes_max,
		 runtime->hw.period_bytes_min,
		 runtime->hw.period_bytes_max,
		 runtime->hw.periods_min,
		 runtime->hw.periods_max,
		 runtime->hw.fifo_size);
}

static unsigned int artemis_pcm3060_max_nonzero(unsigned int a, unsigned int b)
{
	if (!a)
		return b;
	if (!b)
		return a;

	return max(a, b);
}

static unsigned int artemis_pcm3060_min_nonzero(unsigned int a, unsigned int b)
{
	if (!a)
		return b;
	if (!b)
		return a;

	return min(a, b);
}

static int artemis_pcm3060_link_stream(const struct snd_soc_pcm_runtime *rtd)
{
	if (rtd->dai_link->playback_only)
		return SNDRV_PCM_STREAM_PLAYBACK;
	if (rtd->dai_link->capture_only)
		return SNDRV_PCM_STREAM_CAPTURE;

	return -1;
}

static bool artemis_pcm3060_runtime_hw_is_empty(const struct snd_pcm_runtime *runtime)
{
	return !runtime->hw.info &&
	       !runtime->hw.formats &&
	       !runtime->hw.rates &&
	       !runtime->hw.rate_min &&
	       !runtime->hw.rate_max &&
	       !runtime->hw.channels_min &&
	       !runtime->hw.channels_max &&
	       !runtime->hw.buffer_bytes_max &&
	       !runtime->hw.period_bytes_min &&
	       !runtime->hw.period_bytes_max &&
	       !runtime->hw.periods_min &&
	       !runtime->hw.periods_max &&
	       !runtime->hw.fifo_size;
}

static void artemis_pcm3060_repair_runtime_hw(struct snd_pcm_substream *substream)
{
	struct snd_soc_pcm_runtime *rtd = substream->private_data;
	struct snd_pcm_runtime *runtime = substream->runtime;
	struct snd_soc_dai *cpu_dai = snd_soc_rtd_to_cpu(rtd, 0);
	struct snd_soc_dai *codec_dai = snd_soc_rtd_to_codec(rtd, 0);
	const struct snd_soc_pcm_stream *cpu_caps;
	const struct snd_soc_pcm_stream *codec_caps;
	u64 merged_formats;
	unsigned int merged_rates;
	unsigned int merged_rate_min;
	unsigned int merged_rate_max;
	unsigned int merged_channels_min;
	unsigned int merged_channels_max;
	bool seeded_fallback = false;
	bool repaired = false;

	if (!cpu_dai || !codec_dai || !cpu_dai->driver || !codec_dai->driver)
		return;

	cpu_caps = snd_soc_dai_get_pcm_stream(cpu_dai, substream->stream);
	codec_caps = snd_soc_dai_get_pcm_stream(codec_dai, substream->stream);
	if (!cpu_caps || !codec_caps)
		return;

	merged_formats = cpu_caps->formats & codec_caps->formats;
	merged_rates = snd_pcm_rate_mask_intersect(cpu_caps->rates, codec_caps->rates);
	merged_rate_min = artemis_pcm3060_max_nonzero(cpu_caps->rate_min,
						      codec_caps->rate_min);
	merged_rate_max = artemis_pcm3060_min_nonzero(cpu_caps->rate_max,
						      codec_caps->rate_max);
	merged_channels_min = max(cpu_caps->channels_min, codec_caps->channels_min);
	merged_channels_max = min(cpu_caps->channels_max, codec_caps->channels_max);

	if (artemis_pcm3060_runtime_hw_is_empty(runtime)) {
		snd_soc_set_runtime_hwparams(substream,
					      &artemis_pcm3060_fallback_hw[substream->stream]);
		seeded_fallback = true;
		repaired = true;
	}

	if (!runtime->hw.formats && merged_formats) {
		runtime->hw.formats = merged_formats;
		repaired = true;
	}

	if (!runtime->hw.rates && merged_rates) {
		runtime->hw.rates = merged_rates;
		repaired = true;
	}

	if ((!runtime->hw.rate_min || !runtime->hw.rate_max ||
	     runtime->hw.rate_min > runtime->hw.rate_max) &&
	    merged_rate_min && merged_rate_max &&
	    merged_rate_min <= merged_rate_max) {
		runtime->hw.rate_min = merged_rate_min;
		runtime->hw.rate_max = merged_rate_max;
		repaired = true;
	}

	if ((!runtime->hw.channels_min || !runtime->hw.channels_max ||
	     runtime->hw.channels_min > runtime->hw.channels_max) &&
	    merged_channels_min && merged_channels_max &&
	    merged_channels_min <= merged_channels_max) {
		runtime->hw.channels_min = merged_channels_min;
		runtime->hw.channels_max = merged_channels_max;
		repaired = true;
	}

	if (!repaired)
		return;

	if (runtime->hw.formats)
		snd_pcm_hw_constraint_mask64(runtime, SNDRV_PCM_HW_PARAM_FORMAT,
					      runtime->hw.formats);
	if (runtime->hw.rate_min && runtime->hw.rate_max &&
	    runtime->hw.rate_min <= runtime->hw.rate_max)
		snd_pcm_hw_constraint_minmax(runtime, SNDRV_PCM_HW_PARAM_RATE,
					      runtime->hw.rate_min,
					      runtime->hw.rate_max);
	if (runtime->hw.channels_min && runtime->hw.channels_max &&
	    runtime->hw.channels_min <= runtime->hw.channels_max)
		snd_pcm_hw_constraint_minmax(runtime, SNDRV_PCM_HW_PARAM_CHANNELS,
					      runtime->hw.channels_min,
					      runtime->hw.channels_max);
	snd_pcm_limit_hw_rates(runtime);
	dev_warn(rtd->dev,
		 "startup repaired runtime link=%s stream=%d seeded_fallback=%u merged_formats=0x%llx merged_rates=0x%x merged_rate=%u-%u merged_channels=%u-%u final_info=0x%x final_formats=0x%llx final_rates=0x%x final_rate=%u-%u final_channels=%u-%u final_buffer=%zu final_period=%zu-%zu final_periods=%u-%u final_fifo=%zu\n",
		 rtd->dai_link->name ?: "unknown",
		 substream->stream,
		 seeded_fallback,
		 (unsigned long long)merged_formats,
		 merged_rates,
		 merged_rate_min,
		 merged_rate_max,
		 merged_channels_min,
		 merged_channels_max,
		 runtime->hw.info,
		 (unsigned long long)runtime->hw.formats,
		 runtime->hw.rates,
		 runtime->hw.rate_min,
		 runtime->hw.rate_max,
		 runtime->hw.channels_min,
		 runtime->hw.channels_max,
		 runtime->hw.buffer_bytes_max,
		 runtime->hw.period_bytes_min,
		 runtime->hw.period_bytes_max,
		 runtime->hw.periods_min,
		 runtime->hw.periods_max,
		 runtime->hw.fifo_size);
}

static int artemis_pcm3060_set_tdm_slot(struct snd_soc_dai *dai)
{
	if (!dai->driver || !dai->driver->ops || !dai->driver->ops->set_tdm_slot)
		return -ENOTSUPP;

	return dai->driver->ops->set_tdm_slot(dai,
					      ARTEMIS_PCM3060_TDM_MASK,
					      ARTEMIS_PCM3060_TDM_MASK,
					      ARTEMIS_PCM3060_TDM_SLOTS,
					      ARTEMIS_PCM3060_TDM_SLOT_WIDTH);
}

static int artemis_pcm3060_set_bclk_ratio(struct snd_soc_dai *dai)
{
	if (!dai->driver || !dai->driver->ops || !dai->driver->ops->set_bclk_ratio)
		return -ENOTSUPP;

	return dai->driver->ops->set_bclk_ratio(dai, ARTEMIS_PCM3060_BCLK_RATIO);
}

static int artemis_pcm3060_configure_runtime(struct snd_soc_pcm_runtime *rtd)
{
	struct snd_soc_dai *cpu_dai = snd_soc_rtd_to_cpu(rtd, 0);
	struct snd_soc_dai *codec_dai = snd_soc_rtd_to_codec(rtd, 0);
	int ret;

	dev_info(rtd->dev,
		 "configure_runtime link=%s cpu_dai=%s codec_dai=%s\n",
		 rtd->dai_link->name ?: "unknown",
		 cpu_dai->name ?: "unknown",
		 codec_dai->name ?: "unknown");
	ret = artemis_pcm3060_link_stream(rtd);
	if (ret >= 0)
		artemis_pcm3060_log_runtime_caps(rtd, "configure_runtime", ret);

	/* Codec side: PCM3060 consumes BCLK/LRCK (slave) */
	ret = snd_soc_dai_set_fmt(codec_dai,
				  SND_SOC_DAIFMT_I2S |
				  SND_SOC_DAIFMT_NB_NF |
				  SND_SOC_DAIFMT_CBC_CFC);
	if (ret && ret != -ENOTSUPP) {
		dev_err(rtd->dev, "codec set_fmt failed: %d\n", ret);
		return ret;
	}
	dev_info(rtd->dev, "codec set_fmt -> %d\n", ret);

	ret = artemis_pcm3060_set_tdm_slot(cpu_dai);
	if (ret && ret != -ENOTSUPP) {
		dev_err(rtd->dev, "cpu set_tdm_slot failed: %d\n", ret);
		return ret;
	}
	dev_info(rtd->dev, "cpu set_tdm_slot -> %d\n", ret);

	ret = artemis_pcm3060_set_bclk_ratio(cpu_dai);
	if (ret && ret != -ENOTSUPP) {
		dev_err(rtd->dev, "cpu set_bclk_ratio failed: %d\n", ret);
		return ret;
	}
	dev_info(rtd->dev, "cpu set_bclk_ratio -> %d\n", ret);

	ret = artemis_pcm3060_set_tdm_slot(codec_dai);
	if (ret && ret != -ENOTSUPP) {
		dev_err(rtd->dev, "codec set_tdm_slot failed: %d\n", ret);
		return ret;
	}
	dev_info(rtd->dev, "codec set_tdm_slot -> %d\n", ret);

	ret = artemis_pcm3060_set_bclk_ratio(codec_dai);
	if (ret && ret != -ENOTSUPP) {
		dev_err(rtd->dev, "codec set_bclk_ratio failed: %d\n", ret);
		return ret;
	}
	dev_info(rtd->dev, "codec set_bclk_ratio -> %d\n", ret);

	ret = snd_soc_dai_set_sysclk(codec_dai, 0, ARTEMIS_PCM3060_MCLK_HZ,
				     SND_SOC_CLOCK_IN);
	if (ret && ret != -ENOTSUPP) {
		dev_err(rtd->dev, "codec set_sysclk failed: %d\n", ret);
		return ret;
	}
	dev_info(rtd->dev, "codec set_sysclk -> %d\n", ret);

	return 0;
}

static int artemis_pcm3060_link_init(struct snd_soc_pcm_runtime *rtd)
{
	return artemis_pcm3060_configure_runtime(rtd);
}

static int artemis_pcm3060_hw_params(struct snd_pcm_substream *substream,
				     struct snd_pcm_hw_params *params)
{
	struct snd_soc_pcm_runtime *rtd = substream->private_data;

	dev_info(rtd->dev,
		 "hw_params link=%s stream=%d rate=%u channels=%u width=%u format=%u\n",
		 rtd->dai_link->name ?: "unknown",
		 substream->stream,
		 params_rate(params),
		 params_channels(params),
		 params_width(params),
		 params_format(params));

	return artemis_pcm3060_configure_runtime(rtd);
}

static int artemis_pcm3060_startup(struct snd_pcm_substream *substream)
{
	struct snd_soc_pcm_runtime *rtd = substream->private_data;
	struct snd_pcm_runtime *runtime = substream->runtime;

	dev_info(rtd->dev,
		 "startup link=%s stream=%d formats=0x%llx rates=0x%x channels=%u-%u\n",
		 rtd->dai_link->name ?: "unknown",
		 substream->stream,
		 (unsigned long long)runtime->hw.formats,
		 runtime->hw.rates,
		 runtime->hw.channels_min,
		 runtime->hw.channels_max);
	artemis_pcm3060_log_runtime_caps(rtd, "startup", substream->stream);
	artemis_pcm3060_log_runtime_hw(rtd, runtime, "startup before repair",
					 substream->stream);
	artemis_pcm3060_repair_runtime_hw(substream);
	artemis_pcm3060_log_runtime_hw(rtd, runtime, "startup after repair",
					 substream->stream);

	return 0;
}

static const struct snd_soc_ops artemis_pcm3060_ops = {
	.startup = artemis_pcm3060_startup,
	.hw_params = artemis_pcm3060_hw_params,
};

static void artemis_pcm3060_disable_mclk(void *data)
{
	clk_disable_unprepare(data);
}

static int artemis_pcm3060_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct artemis_pcm3060_priv *priv;
	int ret;

	priv = devm_kzalloc(dev, sizeof(*priv), GFP_KERNEL);
	if (!priv)
		return -ENOMEM;

	priv->i2s_np = of_parse_phandle(dev->of_node, "i2s-controller", 0);
	priv->codec_np = of_parse_phandle(dev->of_node, "audio-codec", 0);

	if (!priv->i2s_np || !priv->codec_np) {
		dev_err(dev, "missing i2s-controller or audio-codec phandle\n");
		ret = -EINVAL;
		goto err_put_nodes;
	}
		priv->mclk = devm_clk_get(dev, "mclk");
	if (IS_ERR(priv->mclk))
		return dev_err_probe(dev, PTR_ERR(priv->mclk), "failed to get mclk\n");

	ret = clk_set_rate(priv->mclk, ARTEMIS_PCM3060_MCLK_HZ);
	if (ret)
		return dev_err_probe(dev, ret, "failed to set mclk rate\n");

	ret = clk_prepare_enable(priv->mclk);
	if (ret)
		return dev_err_probe(dev, ret, "failed to enable mclk\n");

	ret = devm_add_action_or_reset(dev, artemis_pcm3060_disable_mclk, priv->mclk);
	if (ret)
		return ret;

	dev_info(dev,
		 "Artemis PCM3060 probe diag=%s i2s_np=%pOF codec_np=%pOF target_mclk=%u actual_mclk=%lu\n",
		 ARTEMIS_PCM3060_DIAG_VERSION,
		 priv->i2s_np,
		 priv->codec_np,
		 ARTEMIS_PCM3060_MCLK_HZ,
		 clk_get_rate(priv->mclk));

	priv->card.owner = THIS_MODULE;
	priv->card.dev = dev;
	priv->card.dai_link = priv->links;
	priv->card.num_links = 2;
	priv->card.fully_routed = false;

	ret = snd_soc_of_parse_card_name(&priv->card, "model");
	if (ret)
		priv->card.name = "Artemis PCM3060";

	/* Playback: Pi -> PCM3060 DAC */
	priv->links[0].name = "PCM3060 Playback";
	priv->links[0].stream_name = "Playback";
	priv->links[0].dai_fmt = SND_SOC_DAIFMT_I2S |
				 SND_SOC_DAIFMT_NB_NF |
				 SND_SOC_DAIFMT_CBC_CFC;
	priv->links[0].playback_only = 1;
	priv->links[0].init = artemis_pcm3060_link_init;
	priv->links[0].ops = &artemis_pcm3060_ops;

	priv->links[0].cpus = &priv->cpus[0];
	priv->links[0].num_cpus = 1;
	priv->links[0].platforms = &priv->platforms[0];
	priv->links[0].num_platforms = 1;
	priv->links[0].codecs = &priv->codecs[0];
	priv->links[0].num_codecs = 1;

	priv->cpus[0].of_node = priv->i2s_np;
	priv->platforms[0].of_node = priv->i2s_np;
	priv->codecs[0].of_node = priv->codec_np;
	priv->codecs[0].dai_name = "pcm3060-dac";

	/* Capture: PCM3060 ADC -> Pi */
	priv->links[1].name = "PCM3060 Capture";
	priv->links[1].stream_name = "Capture";
	priv->links[1].dai_fmt = SND_SOC_DAIFMT_I2S |
				 SND_SOC_DAIFMT_NB_NF |
				 SND_SOC_DAIFMT_CBC_CFC;
	priv->links[1].capture_only = 1;
	priv->links[1].init = artemis_pcm3060_link_init;
	priv->links[1].ops = &artemis_pcm3060_ops;

	priv->links[1].cpus = &priv->cpus[1];
	priv->links[1].num_cpus = 1;
	priv->links[1].platforms = &priv->platforms[1];
	priv->links[1].num_platforms = 1;
	priv->links[1].codecs = &priv->codecs[1];
	priv->links[1].num_codecs = 1;

	priv->cpus[1].of_node = priv->i2s_np;
	priv->platforms[1].of_node = priv->i2s_np;
	priv->codecs[1].of_node = priv->codec_np;
	priv->codecs[1].dai_name = "pcm3060-adc";

	platform_set_drvdata(pdev, priv);
	snd_soc_card_set_drvdata(&priv->card, priv);

	ret = devm_snd_soc_register_card(dev, &priv->card);
	if (ret) {
		dev_err_probe(dev, ret, "failed to register card\n");
		goto err_put_nodes;
	}

	dev_info(dev, "Artemis PCM3060 sound card registered\n");
	return 0;

err_put_nodes:
	of_node_put(priv->i2s_np);
	of_node_put(priv->codec_np);
	return ret;
}

static const struct of_device_id artemis_pcm3060_of_match[] = {
	{ .compatible = "trinitylabs,artemis-pcm3060" },
	{ }
};
MODULE_DEVICE_TABLE(of, artemis_pcm3060_of_match);

static struct platform_driver artemis_pcm3060_driver = {
	.driver = {
		.name = "artemis-pcm3060",
		.of_match_table = artemis_pcm3060_of_match,
	},
	.probe = artemis_pcm3060_probe,
};
module_platform_driver(artemis_pcm3060_driver);

MODULE_AUTHOR("Harry");
MODULE_DESCRIPTION("Artemis PCM3060 full-duplex ASoC machine driver");
MODULE_LICENSE("GPL");
