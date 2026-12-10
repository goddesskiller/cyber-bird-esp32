.section .rodata
.align 4
.global click_pcm_start
.global click_pcm_end
click_pcm_start:
.incbin "assets/media/click.pcm"
click_pcm_end:

.global world_rgb565_start
.global world_rgb565_end
world_rgb565_start:
.incbin "assets/bird-maps/world.rgb565"
world_rgb565_end:
