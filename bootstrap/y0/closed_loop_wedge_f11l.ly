system Foo {
  store DataStore : String
  stream Notify : String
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
  import patch P {
    code "hi"
  }
}
