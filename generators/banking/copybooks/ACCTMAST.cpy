      * Header record (padded to the data record length). EXTRACT-TYPE: F full snapshot, D delta.
       01  ACCTMAST-HEADER.
           05  REC-TYPE               PIC X(1).           *> pos 1-1
           05  FILE-ID                PIC X(8).           *> pos 2-9
           05  BUSINESS-DATE          PIC 9(8).           *> pos 10-17
           05  EXTRACT-TYPE           PIC X(1).           *> pos 18-18
           05  CREATED-TS             PIC 9(14).          *> pos 19-32

      * Moustache Bank core banking extract - generated from generators/banking/fixed_width.py.
      * ASCII, one record per line, every line 76 characters. Record types: H header, D data, T trailer.
      * OPEN-DATE / CLOSE-DATE: CYYDDD (C 0 = 19xx, 1 = 20xx; DDD = day of year), 0000000 = none.
      * OPEN-BAL: balance at go-live 2025-01-01, zoned decimal, sign overpunched in the last byte
      * ({=+0 A=+1 .. I=+9, }=-0 J=-1 .. R=-9).
       01  ACCTMAST-DATA.
           05  REC-TYPE               PIC X(1).           *> pos 1-1
           05  ACTION-CODE            PIC X(1).           *> pos 2-2
           05  ACCT-NO                PIC X(12).          *> pos 3-14
           05  CUST-ID                PIC X(10).          *> pos 15-24
           05  PRODUCT                PIC X(3).           *> pos 25-27
           05  OPEN-DATE              PIC 9(7).           *> pos 28-34
           05  CLOSE-DATE             PIC 9(7).           *> pos 35-41
           05  STATUS                 PIC X(1).           *> pos 42-42
           05  INT-RATE               PIC 9V9(4).         *> pos 43-47
           05  OD-LIMIT               PIC 9(7)V99.        *> pos 48-56
           05  OPEN-BAL               PIC S9(11)V99.      *> pos 57-69
           05  CURRENCY               PIC X(3).           *> pos 70-72
           05  BRANCH                 PIC X(4).           *> pos 73-76

      * Trailer record: number of D records.
       01  ACCTMAST-TRAILER.
           05  REC-TYPE               PIC X(1).           *> pos 1-1
           05  RECORD-COUNT           PIC 9(9).           *> pos 2-10
