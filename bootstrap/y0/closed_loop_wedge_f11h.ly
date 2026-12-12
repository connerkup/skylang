system Foo {
  store DataStore : String
  entity Bar {
    count: Int
  }
  contract C() {
    onExecute {
    }
  }
  seam S {
    onRun {
    }
  }
  stitch Msg {
    Ping()
  }
  import patch P {
    code "hi"
  }
}
