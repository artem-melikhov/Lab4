; Импортировать код и C-строку из отдельно собранного модуля
.text
.global _start
.extern emit, message
_start:
    la r3, pointer
    ldw r1, [r3]
    call emit
    la r3, scratch
    li r4, 7
    stw r4, [r3]
done:
    halt

.data
.byte 0x7e
.align 4
pointer:
.word message

.bss
.align 8
scratch:
.space 4
