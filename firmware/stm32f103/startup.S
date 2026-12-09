.syntax unified
.cpu cortex-m3
.thumb

.section .vectors, "a", %progbits
.global vector_table
vector_table:
.word _estack
.word Reset_Handler
.rept 14
.word Default_Handler
.endr

.text
.thumb_func
.global Reset_Handler
Reset_Handler:
    cpsid i
    ldr r0, =_sidata
    ldr r1, =_sdata
    ldr r2, =_edata
1:  cmp r1, r2
    bcs 2f
    ldr r3, [r0], #4
    str r3, [r1], #4
    b 1b
2:  ldr r1, =_sbss
    ldr r2, =_ebss
    movs r3, #0
3:  cmp r1, r2
    bcs 4f
    str r3, [r1], #4
    b 3b
4:  bl main

.thumb_func
Default_Handler:
    b Default_Handler
