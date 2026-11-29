#include <stdio.h>
#include <stdlib.h>
#include <setjmp.h>
#include <jpeglib.h>

struct city_jpeg_error { struct jpeg_error_mgr base; jmp_buf target; };
static void city_jpeg_fail(j_common_ptr info) {
    struct city_jpeg_error *error=(struct city_jpeg_error *)info->err;
    longjmp(error->target,1);
}

int city_jpeg_encode(const unsigned char *rgb,int width,int height,int channels,int quality,
                     unsigned char **output,unsigned long *size) {
    struct jpeg_compress_struct info={0};
    struct city_jpeg_error error;
    *output=NULL;*size=0;
    info.err=jpeg_std_error(&error.base);error.base.error_exit=city_jpeg_fail;
    if(setjmp(error.target)) { jpeg_destroy_compress(&info);free(*output);*output=NULL;return -1; }
    jpeg_create_compress(&info);jpeg_mem_dest(&info,output,size);
    info.image_width=width;info.image_height=height;info.input_components=channels;
    info.in_color_space=channels==4?JCS_EXT_BGRA:JCS_RGB;
    jpeg_set_defaults(&info);jpeg_set_quality(&info,quality,TRUE);
    for(int i=0;i<3;i++)info.comp_info[i].h_samp_factor=info.comp_info[i].v_samp_factor=1;
    info.dct_method=JDCT_IFAST;info.optimize_coding=FALSE;
    jpeg_start_compress(&info,TRUE);
    while(info.next_scanline<info.image_height) {
        JSAMPROW row=(JSAMPROW)(rgb+info.next_scanline*width*channels);
        jpeg_write_scanlines(&info,&row,1);
    }
    jpeg_finish_compress(&info);jpeg_destroy_compress(&info);return 0;
}
void city_jpeg_free(void *buffer) { free(buffer); }
