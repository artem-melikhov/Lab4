; Вывести байт статической C-строки, сохранив адрес возврата
.text
.align 8
.global emit, message
emit:
    ldb r2, [r1]
    beq r2, r0, done
    out r2, 1
done:
    ret

.data
message:
.asciz "A"

.bss
.space 3
